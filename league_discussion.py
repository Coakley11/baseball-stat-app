"""League Discussion Room: membership, identity and the room's actions (assignment Part 9).

Every call re-checks on the app server, against the STORED Shared League document, that the signed-in
account is the commissioner or owns a claimed team (a pending invite or a reservation is not enough).
The browser never decides membership or visibility: private messages are filtered by the store query
(``league_discussion_store``) for the viewer's own account ids, so other managers' requests never
return them. Nothing here touches Live Draft rooms, chat or timers (Part 9: full isolation).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, MutableMapping

from league_discussion_store import (
    LeagueDiscussionStore,
    get_league_discussion_store,
    new_message,
)

ONLINE_WITHIN_SEC = 60.0
PRESENCE_EVERY_SEC = 20.0
SEEN_KEY = "_league_discussion_last_seq"
PRESENCE_KEY = "_league_discussion_presence_at"
CACHE_KEY = "_league_discussion_messages"
ROOM_LEAGUE_KEY = "_league_discussion_league_id"
PRESENCE_ERROR_KEY = "_league_discussion_presence_error"
# Keys the league switch must not change while a draft is in progress (activation's legacy aliases).
DRAFT_SETTING_KEYS = ("room_your_team", "room_format")  # set when the room was opened for a specific league


@dataclass
class RoomAccess:
    ok: bool
    reason: str = ""
    league_id: str = ""
    league_name: str = ""
    member_id: str = ""
    viewer_ids: list[str] = field(default_factory=list)
    display_name: str = ""
    team: str = ""
    teams: list[str] = field(default_factory=list)
    is_commissioner: bool = False
    members: list[dict[str, str]] = field(default_factory=list)
    document: dict[str, Any] | None = None


def _display_name(session: MutableMapping[str, Any]) -> str:
    try:
        from fantasy_shared_league_startup_sync import session_auth_email

        email = str(session_auth_email(session) or "")
    except ImportError:
        email = ""
    return email.split("@", 1)[0] if email else "Manager"


def league_members(document: dict[str, Any] | None) -> list[dict[str, str]]:
    """Commissioner and every claimed team's owner (account id, label, team). Never emails."""
    from fantasy_shared_league_authz import commissioner_ids, is_team_reservation

    out: dict[str, dict[str, str]] = {}
    for team, record in ((document or {}).get("team_ownership") or {}).items():
        if not isinstance(record, dict) or is_team_reservation(record):
            continue
        uid = str(record.get("user_id") or record.get("account_user_id") or "").strip()
        if not uid:
            continue
        name = str(record.get("display_name") or record.get("owner_name") or "").strip()
        name = name.split("@", 1)[0] if name else f"{team} manager"
        out.setdefault(uid, {"member_id": uid, "name": name, "team": str(team)})
    for cid in commissioner_ids(document):
        if cid and cid not in out:
            out[cid] = {"member_id": cid, "name": "Commissioner", "team": ""}
        elif cid:
            out[cid]["name"] = f"{out[cid]['name']} (commissioner)"
    return sorted(out.values(), key=lambda m: (m["team"] == "", m["team"].lower(), m["name"].lower()))


def resolve_room(session: MutableMapping[str, Any], league_id: str = "") -> RoomAccess:
    """The room for ``league_id`` (default: the active Shared League), if this account may enter it."""
    try:
        from fantasy_league_identity import resolve_canonical_league_id
        from fantasy_shared_league_authz import (
            _ids_match,
            is_league_commissioner,
            owned_teams,
            verified_account_ids,
        )
        from fantasy_shared_league_store import load_shared_league
    except ImportError:
        return RoomAccess(False, "League rooms are unavailable in this build.")
    # Sign-in first (2026-12-08): a render before sign-in or before the workspace restore finished used to say
    # "Choose a Shared League first" — misleading while the league was still loading.
    ids = verified_account_ids(session)
    if not ids:
        return RoomAccess(False, "Sign in to enter your league's discussion room.")
    lid = str(league_id or session.get(ROOM_LEAGUE_KEY) or "").strip()  # the room's league, when one was chosen
    if not lid:
        try:
            from fantasy_league_context import get_active_league_context

            # The official Active League from Saved Draft Library — never a temporary Simulator / Live Draft
            # research context, which has no discussion room (owner requirement 2026-12-08).
            lid = str(resolve_canonical_league_id(
                get_active_league_context(session, respect_source_priority=False)) or "").strip()
        except ImportError:
            lid = ""
    if not lid:
        return RoomAccess(False, "Choose a Shared League first (Saved Draft Library → Set active).")
    document = load_shared_league(lid)  # returns nothing to a non-member (store-level read check)
    if not isinstance(document, dict):
        return RoomAccess(False, "This league's discussion room is only open to its members. If this is your own "
                                 "league, it may not be a Shared League yet (Saved Draft Library → Create Shared League).",
                          league_id=lid)
    commissioner = is_league_commissioner(session, document)
    teams = sorted(owned_teams(session, document))
    if not commissioner and not teams:
        return RoomAccess(False, "Only the commissioner and managers with a claimed team can enter.", league_id=lid)
    members = league_members(document)
    # This account's id as the league records it (rooms use the Auth id, leagues the suite id).
    member_id = next((m["member_id"] for m in members if _ids_match(m["member_id"], ids)), ids[0])
    meta = document.get("metadata") if isinstance(document.get("metadata"), dict) else {}
    return RoomAccess(
        True, league_id=lid, league_name=str(meta.get("league_name") or document.get("league_name") or "League"),
        member_id=member_id, viewer_ids=list(dict.fromkeys([member_id, *ids])), display_name=_display_name(session),
        team=teams[0] if teams else "", teams=teams, is_commissioner=commissioner, members=members, document=document,
    )


def post(session: MutableMapping[str, Any], body: str, *, recipient_id: str = "", announcement: bool = False,
         client_message_id: str = "", store: LeagueDiscussionStore | None = None,
         access: RoomAccess | None = None) -> tuple[bool, str, dict[str, Any] | None]:
    access = access or resolve_room(session)
    if not access.ok:
        return False, access.reason, None
    if not " ".join(str(body or "").split()):
        return False, "Type a message first.", None
    if announcement and not access.is_commissioner:
        return False, "Only the commissioner can post announcements.", None
    if announcement and recipient_id:
        return False, "Announcements go to everyone.", None
    if recipient_id:
        if recipient_id in access.viewer_ids:
            return False, "You can't send a private message to yourself.", None
        if recipient_id not in {m["member_id"] for m in access.members}:
            return False, "That manager isn't a member of this league.", None
    msg = new_message(league_id=access.league_id, sender_id=access.member_id, sender_name=access.display_name,
                      sender_team=access.team, body=body, recipient_id=recipient_id,
                      kind="announcement" if announcement else "message", client_message_id=client_message_id)
    try:
        row = (store or get_league_discussion_store()).append(msg)
    except Exception as exc:  # storage down: say so; the caller keeps the typed text
        return False, f"Message not sent ({type(exc).__name__}). Try again.", None
    return True, "", row


def fetch_new(session: MutableMapping[str, Any], *, store: LeagueDiscussionStore | None = None,
              access: RoomAccess | None = None) -> tuple[bool, str, list[dict[str, Any]]]:
    """Messages this viewer may see that arrived since the last call (incremental; cached per league)."""
    access = access or resolve_room(session)
    if not access.ok:
        return False, access.reason, []
    cache = session.get(CACHE_KEY)
    if not isinstance(cache, dict) or cache.get("league_id") != access.league_id or cache.get("viewer") != access.member_id:
        cache = {"league_id": access.league_id, "viewer": access.member_id, "messages": [], "last_seq": 0}
    try:
        rows = (store or get_league_discussion_store()).fetch(access.league_id, access.viewer_ids,
                                                             after_seq=int(cache["last_seq"]))
    except Exception as exc:
        return False, f"Couldn't load messages ({type(exc).__name__}).", list(cache["messages"])
    if rows:
        cache["messages"] = (cache["messages"] + rows)[-500:]
        cache["last_seq"] = max(int(r.get("seq") or 0) for r in rows)
    session[CACHE_KEY] = cache
    return True, "", list(cache["messages"])


def delete(session: MutableMapping[str, Any], message_id: str, *, store: LeagueDiscussionStore | None = None,
           access: RoomAccess | None = None) -> tuple[bool, str]:
    access = access or resolve_room(session)
    if not access.ok:
        return False, access.reason
    if not access.is_commissioner:
        return False, "Only the commissioner can remove messages."
    ok = (store or get_league_discussion_store()).delete(access.league_id, message_id, deleted_by=access.member_id)
    if ok:
        cache = session.get(CACHE_KEY)
        if isinstance(cache, dict):
            cache["messages"] = [m for m in cache.get("messages") or [] if m.get("message_id") != message_id]
    return ok, "" if ok else "Message not found."


def heartbeat(session: MutableMapping[str, Any], *, store: LeagueDiscussionStore | None = None,
              access: RoomAccess | None = None, now: float | None = None) -> None:
    """Mark this member present (at most every PRESENCE_EVERY_SEC; a tiny upsert, never the league doc)."""
    access = access or resolve_room(session)
    if not access.ok:
        return
    now = time.monotonic() if now is None else now
    last = session.get(PRESENCE_KEY)
    if isinstance(last, dict) and last.get("league_id") == access.league_id and now - float(last.get("at") or 0) < PRESENCE_EVERY_SEC:
        return
    try:
        (store or get_league_discussion_store()).touch_presence(access.league_id, access.member_id,
                                                                display_name=access.display_name, team=access.team)
        session[PRESENCE_KEY] = {"league_id": access.league_id, "at": now}
        session.pop(PRESENCE_ERROR_KEY, None)
    except Exception as exc:  # shown in the room, never swallowed
        session[PRESENCE_ERROR_KEY] = f"Your online status couldn't be saved ({type(exc).__name__})."


def online_member_ids(presence_rows: list[dict[str, Any]], *, now_utc: float | None = None) -> set[str]:
    from datetime import datetime

    now_utc = time.time() if now_utc is None else now_utc
    out = set()
    for row in presence_rows:
        try:
            seen = datetime.fromisoformat(str(row.get("last_seen_at") or "").replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        if now_utc - seen <= ONLINE_WITHIN_SEC:
            out.add(str(row.get("member_id") or ""))
    return out


def _names(refs: Any) -> list[str]:
    out = []
    for r in refs if isinstance(refs, list) else []:
        name = str(r.get("player_name") or r.get("name") or "") if isinstance(r, dict) else str(r or "")
        if name.strip():
            out.append(name.strip())
    return out


def trade_summary(access: RoomAccess, *, limit: int = 10) -> dict[str, list[dict[str, Any]]]:
    """Completed trades (public league news) and, privately, the viewer's own pending offers.

    Read from the stored league only; proposing, accepting and countering stay in the Trade Center
    with its existing checks (ownership, roster legality, commissioner rules)."""
    proposals = [p for p in ((access.document or {}).get("trade_proposals") or []) if isinstance(p, dict)]
    mine = set(access.teams)
    completed, pending = [], []
    for p in proposals:
        status = str(p.get("status") or "").lower()
        a, b = str(p.get("proposer_team") or ""), str(p.get("recipient_team") or "")
        row = {"proposal_id": str(p.get("proposal_id") or ""), "a": a, "b": b, "a_gives": _names(p.get("proposer_gives")),
               "b_gives": _names(p.get("proposer_receives")), "when": str(p.get("accepted_at") or p.get("updated_at")
                                                                       or p.get("created_at") or "")}
        if status == "accepted":
            completed.append(row)
        elif status == "pending" and (a in mine or b in mine):
            row["direction"] = "sent" if a in mine else "received"
            pending.append(row)
    completed.sort(key=lambda r: r["when"], reverse=True)
    pending.sort(key=lambda r: r["when"], reverse=True)
    return {"completed": completed[:limit], "pending": pending[:limit]}


def draft_in_progress(session: MutableMapping[str, Any]) -> bool:
    """A Live Draft that isn't finished, or a Draft Room Simulator board with picks."""
    room = session.get("live_draft_room")
    if isinstance(room, dict) and str(room.get("status") or "") in ("not_started", "in_progress", "paused"):
        return True
    table = session.get("draft_room_table")
    try:
        return bool(table is not None and "Player" in table.columns
                    and table["Player"].astype(str).str.strip().ne("").any())
    except Exception:
        return False


def switch_active_league(session: MutableMapping[str, Any], league_context_id: str) -> tuple[bool, str]:
    """Make a library league the ACTIVE league (same as Saved Draft Library → Set active).

    Draft progress is never touched: activation doesn't write boards, picks, queues or Live Draft rooms,
    and while a draft is in progress the draft's own team/format settings are kept as they were."""
    from fantasy_league_context import activate_league_context, get_league_context

    keep = {k: session.get(k) for k in DRAFT_SETTING_KEYS} if draft_in_progress(session) else None
    # The same activation as Saved Draft Library → Set Active: the saved draft, its league context and the account
    # preference together. Activating only the context was undone on the next render (cloud QA 2026-12-08: the room
    # said "Active league is now …" but stayed on the old league).
    ctx = None
    draft_id = _archive_for_context(session, league_context_id)
    if draft_id:
        try:
            from account_fantasy_preferences import activate_library_selection_and_sync_preferences
            from fantasy_context_source import (
                USE_LIVE_DRAFT_AS_FANTASY_CONTEXT_KEY,
                USE_SIMULATOR_BOARD_AS_FANTASY_CONTEXT_KEY,
            )

            session[USE_LIVE_DRAFT_AS_FANTASY_CONTEXT_KEY] = False
            session[USE_SIMULATOR_BOARD_AS_FANTASY_CONTEXT_KEY] = False
            result = activate_library_selection_and_sync_preferences(session, draft_id=draft_id,
                                                                     reason="league_room_switch")
            if result.get("entry"):
                ctx = result.get("context") or get_league_context(session, league_context_id)
        except ImportError:
            ctx = None
    if ctx is None:
        ctx = activate_league_context(session, league_context_id)
    if keep is not None:
        for k, v in keep.items():
            if v is None:
                session.pop(k, None)
            else:
                session[k] = v
    if not ctx:
        return False, "That league isn't in your Saved Draft Library."
    session.pop(ROOM_LEAGUE_KEY, None)  # the room now simply follows the active league
    session.pop(CACHE_KEY, None)
    meta = ctx.get("metadata") if isinstance(ctx.get("metadata"), dict) else {}
    return True, str(meta.get("league_name") or ctx.get("league_name") or ctx.get("display_name") or ctx.get("name")
                     or "the league")


def _archive_for_context(session: MutableMapping[str, Any], league_context_id: str) -> str:
    """The saved draft behind a league context ("archive:<draft id>", or the archive that points at it)."""
    cid = str(league_context_id or "").strip()
    try:
        from draft_archive_state import get_draft_archive, list_draft_archives
    except ImportError:
        return ""
    if cid.startswith("archive:") and get_draft_archive(session, cid[len("archive:"):]):  # type: ignore[arg-type]
        return cid[len("archive:"):]
    for entry in list_draft_archives(session):  # type: ignore[arg-type]
        if str(entry.get("league_context_id") or "") == cid:
            return str(entry.get("draft_id") or "")
    return ""
