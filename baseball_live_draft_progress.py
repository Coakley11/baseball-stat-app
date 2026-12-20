"""Command Center reporting for the Live Draft lifecycle, as milestones rather than a write per pick.

One Recent Work card per draft (resume key ``bb:live_draft:<room id>``) is updated as the draft moves; the
history of what happened (started, paused, resumed, completed) is separate, appended only at real transitions.
A completed, ended, cancelled or deleted draft stops being "current work": its card is invalidated, so it no
longer offers a resume link. Everything here is best effort: a reporting failure never reaches the draft.
Records carry ids, names and counts only (no chat, no private messages, no sign-in addresses).
"""
from __future__ import annotations

import time
from collections.abc import MutableMapping
from typing import Any

MARK_KEY = "_cc_live_progress"
STATS_KEY = "_cc_live_progress_stats"
PROGRESS_EVERY = 5  # picks between progress updates, besides round boundaries and status changes
MIN_GAP_SECONDS = 20.0  # never two progress writes closer than this
_TERMINAL = {"complete", "completed", "cancelled", "canceled", "ended", "deleted", "expired", "closed"}
_LABEL = {"not_started": "Waiting to start", "in_progress": "In progress", "paused": "Paused"}


def _now() -> float:
    return time.monotonic()


def resume_key(room_id: str) -> str:
    return f"bb:live_draft:{room_id}"


def _stat(session: dict[str, Any], name: str) -> None:
    stats = session.get(STATS_KEY)
    if not isinstance(stats, dict):
        stats = {}
        session[STATS_KEY] = stats
    stats[name] = int(stats.get(name) or 0) + 1


def _room_facts(session: dict[str, Any], room: dict[str, Any]) -> dict[str, Any]:
    cfg = room.get("config") if isinstance(room.get("config"), dict) else {}
    teams = [str(t).strip() for t in (room.get("teams") or cfg.get("teams") or []) if str(t).strip()]
    order = room.get("pick_order") or []
    try:
        per_team = int(cfg.get("picks_per_team") or room.get("picks_per_team") or 0)
    except (TypeError, ValueError):
        per_team = 0
    total = len(order) if order else len(teams) * per_team
    picks = len(room.get("draft_board") or [])
    team = str(session.get("draft_room_participant_team") or cfg.get("your_team") or cfg.get("user_team") or "").strip()
    league = str(cfg.get("league_name") or "").strip()
    return {"rid": str(room.get("draft_room_id") or "").strip(), "teams": teams, "picks": picks, "total": total,
            "team": team, "league": league, "status": str(room.get("status") or "").strip().lower()}


def decide(prev: dict[str, Any] | None, facts: dict[str, Any], now: float) -> tuple[str, str]:
    """(card action, event) for this look at the room. Card: "" | "write" | "invalidate"; event: "" or a name."""
    status, picks = facts["status"], facts["picks"]
    if status in _TERMINAL:
        if prev is not None and prev.get("closed"):
            return "", ""
        # A completion seen as it happens is history; one met after a refresh is not recorded again.
        done_now = prev is not None and status in {"complete", "completed"}
        return "invalidate", "completed_live_draft" if done_now else ""
    if status not in _LABEL:
        return "", ""
    if prev is None:  # first look in this session (a refresh or a join): show the card once, record no event
        return "write", ""
    if status != prev.get("status"):
        event = {"in_progress": "live_draft_resumed" if prev.get("status") == "paused" else "live_draft_started",
                 "paused": "live_draft_paused"}.get(status, "")
        return "write", event
    if picks == prev.get("picks"):
        return "", ""
    teams = max(1, len(facts["teams"]))
    due = picks % teams == 0 or picks - int(prev.get("written_picks") or 0) >= PROGRESS_EVERY
    if due and now - float(prev.get("t") or 0) >= MIN_GAP_SECONDS:
        return "write", ""
    return "", ""


def _card_text(facts: dict[str, Any]) -> tuple[str, str]:
    paused = facts["status"] == "paused"
    title = "Resume Live Draft" if paused else ("Open Live Draft lobby" if facts["status"] == "not_started" else "Continue Live Draft")
    where = facts["league"] or " vs ".join(facts["teams"][:2])
    bits = [b for b in (where, facts["team"]) if b]
    if facts["status"] != "not_started" and facts["total"]:
        bits.append(f"{facts['picks']} of {facts['total']} picks")
    bits.append(_LABEL.get(facts["status"], ""))
    return title, " · ".join(b for b in bits if b)


def _trace(what: str, result: str) -> None:
    """One short server-log line per card write or invalidation (kind and outcome only, no names or ids)."""
    try:
        import sys

        print(f"CC_LIVE_PROGRESS {what} {result}", file=sys.stderr, flush=True)
    except Exception:
        pass


def _write_card(rid: str, title: str, subtitle: str) -> bool:
    """One upsert of the draft's card: no event row. Only where cloud storage and an account exist."""
    try:
        from baseball_resume_card import write_card
        from suite_guest_storage import guest_session
        from suite_storage_config import cloud_storage_enabled

        if guest_session():
            _trace("card", "skipped:guest")
            return False
        if not cloud_storage_enabled():
            _trace("card", "skipped:no_cloud")
            return False
        _trace("card", write_card(resume_key(rid), title, subtitle))
        return True
    except Exception as exc:
        _trace("card", f"failed:{type(exc).__name__}")
        return False


def _write_event(session: dict[str, Any], room: dict[str, Any], event: str, facts: dict[str, Any]) -> bool:
    """One history row for a real transition. It does not touch the card."""
    try:
        from baseball_draft_activity import _record_draft_event, live_draft_activity_metrics

        metrics = live_draft_activity_metrics(room, session=session, activity_type=event, feature="Live Draft Room")
        metrics.update({"state": "completed" if event == "completed_live_draft" else "in_progress",
                        "pick_number": facts["picks"], "total_picks": facts["total"],
                        "league_name": facts["league"], "team_name": facts["team"], "cc_card_kind": "activity",
                        "workstream": "baseball_draft"})
        summary = {"live_draft_started": "Live Draft started", "live_draft_paused": "Live Draft paused",
                   "live_draft_resumed": "Live Draft resumed", "completed_live_draft": "Live Draft completed"}.get(event, event)
        if facts["league"]:
            summary += f" — {facts['league']}"
        _record_draft_event(event, page="Live Draft Room", metrics=metrics, summary=summary, resume_key="",
                            resume_title="", session=session)
        return True
    except Exception:
        return False


def _peer_reported(rid: str, event: str, facts: dict[str, Any]) -> bool:
    """True when another tab of the same account has evidently reported this transition already.

    The account's own card is the shared record (no new table): a status event is a duplicate when the card
    already carries the new status; a completion is a duplicate when the card is already gone. One read per
    transition, never per pick. Any doubt (no cloud, a failed read) answers False, so a transition is at worst
    reported twice and never lost."""
    try:
        from suite_guest_storage import guest_session
        from suite_storage_config import cloud_storage_enabled
        from suite_storage_supabase import load_active_resume_items

        if guest_session() or not cloud_storage_enabled():
            return False
        rows = load_active_resume_items(limit=30, app="baseball")
        if not isinstance(rows, list):
            return False
        card = next((r for r in rows if r.get("item_key") == resume_key(rid)), None)
        if event == "completed_live_draft":
            return card is None
        if card is None:
            return False
        return str(card.get("subtitle") or "").endswith(_LABEL.get(facts["status"], "\0"))
    except Exception:
        return False


def _invalidate(rid: str) -> None:
    try:
        from baseball_resume_card import retire_card
        from suite_guest_storage import guest_session
        from suite_storage_config import cloud_storage_enabled

        if guest_session() or not cloud_storage_enabled():
            return
        _trace("invalidate", f"rows={retire_card(resume_key(rid))}")
    except Exception as exc:
        _trace("invalidate", f"failed:{type(exc).__name__}")


def sync_live_draft_activity(session: dict[str, Any], room: dict[str, Any] | None) -> dict[str, str]:
    """Look at the room (in memory, free) and write only when a milestone is due. Never raises."""
    out = {"card": "", "event": ""}
    try:
        if not isinstance(session, MutableMapping) or not isinstance(room, dict):
            return out
        facts = _room_facts(session, room)
        rid = facts["rid"]
        if not rid:
            return out
        marks = session.get(MARK_KEY)
        if not isinstance(marks, dict):
            marks = {}
            session[MARK_KEY] = marks
        prev = marks.get(rid)
        now = _now()
        card, event = decide(prev, facts, now)
        if card or event:
            _trace("decide", f"card={card or '-'} event={event or '-'} status={facts['status']}")
        if event and _peer_reported(rid, event, facts):
            _stat(session, "peer_already_reported")
            event = ""
            if card in {"write", "invalidate"}:
                card = ""
                marks[rid] = {"status": facts["status"], "picks": facts["picks"], "written_picks": facts["picks"],
                              "t": now, **({"closed": True} if facts["status"] in _TERMINAL else {})}
        if card == "write":
            title, subtitle = _card_text(facts)
            if _write_card(rid, title, subtitle):
                _stat(session, "card_writes")
            marks[rid] = {"status": facts["status"], "picks": facts["picks"], "written_picks": facts["picks"], "t": now}
        elif card == "invalidate":
            _invalidate(rid)
            _stat(session, "card_invalidations")
            marks[rid] = {"status": facts["status"], "picks": facts["picks"], "closed": True, "t": now}
        else:
            if prev is not None and not prev.get("closed"):
                prev["picks"] = facts["picks"]
                prev["status"] = facts["status"]
            if facts["status"] in _TERMINAL and prev is not None:
                prev["closed"] = True
            _stat(session, "looks_without_write")
        if event:
            if _write_event(session, room, event, facts):
                _stat(session, "event_writes")
        out.update(card=card, event=event)
    except Exception:
        pass
    return out


def forget_live_draft(session: dict[str, Any] | None, room_id: str) -> None:
    """The draft was ended, left, cancelled or deleted: it is no longer current work and must not offer a resume link."""
    try:
        rid = str(room_id or "").strip()
        if not rid:
            return
        _invalidate(rid)
        if isinstance(session, MutableMapping):
            marks = session.get(MARK_KEY)
            if isinstance(marks, dict):
                marks.pop(rid, None)  # a later rejoin is a first look again: card only, no repeated "started" event
            _stat(session, "card_invalidations")
    except Exception:
        pass
