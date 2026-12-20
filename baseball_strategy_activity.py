"""Command Center reporting for Draft Strategies and the Global Queue: milestones, one updating card each.

A saved strategy has one Recent Work card (resume key ``bb:strategy:<id>``) that is updated in place; the history
(created, meaningfully changed, deleted) is a separate, short list of events. The Global Queue has one card
(``bb:queue``) that moves only when the queue changes substantially. Deleting a strategy removes its card, so no
resume link points at something that is gone. Records carry ids, the strategy's name and counts only: never
player lists, notes, or anything typed to the assistant. Everything is best effort and never reaches the caller.
"""
from __future__ import annotations

import time
from collections.abc import MutableMapping
from typing import Any

PAGE = "Draft Strategy Assistant"
MARK_KEY = "_cc_strategy_progress"
QUEUE_KEY = "_cc_queue_progress"
MIN_GAP_SECONDS = 30.0  # never two routine updates of one strategy closer than this
QUEUE_STEP = 5  # players added or removed before the queue is reported again
QUEUE_RESUME_KEY = "bb:queue"


def resume_key(strategy_id: str) -> str:
    return f"bb:strategy:{strategy_id}"


def _now() -> float:
    return time.monotonic()


def _cloud_account() -> bool:
    try:
        from suite_guest_storage import guest_session
        from suite_storage_config import cloud_storage_enabled

        return bool(cloud_storage_enabled()) and not guest_session()
    except Exception:
        return False


def _session(session: Any) -> Any:
    if isinstance(session, MutableMapping):
        return session
    try:
        import streamlit as st

        return st.session_state
    except Exception:
        return None


def _facts(strategy: dict[str, Any]) -> dict[str, Any]:
    players = [p for p in (strategy.get("players") or []) if isinstance(p, dict) and p.get("name")]
    ctx = strategy.get("context") if isinstance(strategy.get("context"), dict) else {}
    prefs = strategy.get("preferences") if isinstance(strategy.get("preferences"), dict) else {}
    objectives = sorted(str(k) for k in prefs if str(k).startswith("obj_"))
    return {"id": str(strategy.get("id") or ""), "name": str(strategy.get("name") or "").strip(),
            "players": len(players), "names": sorted(str(p["name"]).lower() for p in players),
            "approach": str(strategy.get("approach") or ""), "objectives": objectives,
            "league": str(ctx.get("league_name") or "").strip()}


def meaningful_change(before: dict[str, Any] | None, after: dict[str, Any]) -> str:
    """"" when nothing worth a history line changed, else a short reason: created, name, players or objectives."""
    if before is None:
        return "created"
    a, b = _facts(before), _facts(after)
    if a["name"] != b["name"]:
        return "renamed"
    if a["names"] != b["names"]:
        return "players"
    if a["objectives"] != b["objectives"] or a["approach"] != b["approach"]:
        return "objectives"
    return ""


def _card(strategy: dict[str, Any]) -> tuple[str, str]:
    f = _facts(strategy)
    bits = [f["name"], f"{f['players']} player{'s' if f['players'] != 1 else ''}"]
    if f["league"]:
        bits.append(f["league"])
    return "Continue Draft Strategy", " · ".join(b for b in bits if b)


def report_strategy_saved(session: Any, before: dict[str, Any] | None, after: dict[str, Any]) -> str:
    """After a strategy was written. Returns what was reported ("" when nothing was). Never raises."""
    try:
        ses = _session(session)
        if ses is None or not _cloud_account() or not isinstance(after, dict) or not after.get("id"):
            return ""
        reason = meaningful_change(before, after)
        marks = ses.get(MARK_KEY)
        if not isinstance(marks, dict):
            marks = {}
            ses[MARK_KEY] = marks
        sid, now = str(after["id"]), _now()
        if not reason and now - float(marks.get(sid) or 0) < MIN_GAP_SECONDS:
            return ""  # a note or other small edit: the card may wait
        title, subtitle = _card(after)
        f = _facts(after)
        event = {"created": "strategy_created", "renamed": "strategy_updated", "players": "strategy_updated",
                 "objectives": "strategy_updated"}.get(reason, "")
        from baseball_activity import _record

        metrics = {"strategy_id": sid, "strategy_name": f["name"], "player_count": f["players"],
                   "approach": f["approach"], "league_name": f["league"], "change": reason or "edit",
                   "cc_card_kind": "continue", "workstream": "baseball_strategy"}
        if event:
            _record(event, page=PAGE, metrics=metrics,
                    summary=f"Draft Strategy {'created' if reason == 'created' else 'updated'} — {f['name']}",
                    resume_key=resume_key(sid), resume_title=title, resume_subtitle=subtitle)
        else:  # the card only
            from suite_storage_supabase import upsert_resume_item
            from suite_deep_links import build_resume_action_url

            upsert_resume_item("baseball", resume_key(sid), title=title, subtitle=subtitle,
                               action_url=build_resume_action_url("baseball", resume_key=resume_key(sid), page=PAGE, metrics=metrics))
        marks[sid] = now
        return event or "card"
    except Exception:
        return ""


def report_strategy_deleted(session: Any, strategy: dict[str, Any] | None) -> None:
    """The strategy moved to Recently deleted: one history line, and its resume link goes away. Never raises."""
    try:
        ses = _session(session)
        if ses is None or not _cloud_account() or not isinstance(strategy, dict) or not strategy.get("id"):
            return
        sid = str(strategy["id"])
        f = _facts(strategy)
        from baseball_activity import _record
        from suite_activity_client import invalidate_resume_item

        _record("strategy_deleted", page=PAGE,
                metrics={"strategy_id": sid, "strategy_name": f["name"], "cc_card_kind": "activity", "workstream": "baseball_strategy"},
                summary=f"Draft Strategy deleted — {f['name']}")
        invalidate_resume_item("baseball", resume_key(sid))
        marks = ses.get(MARK_KEY)
        if isinstance(marks, dict):
            marks.pop(sid, None)
    except Exception:
        pass


def sync_queue_activity(session: Any, queue: list[str]) -> str:
    """Look at the Global Queue (free, in memory) and write only on a substantial change. Never raises."""
    try:
        ses = _session(session)
        if ses is None or not _cloud_account():
            return ""
        n = len(queue or [])
        mark = ses.get(QUEUE_KEY)
        if mark is None:  # first look in this session: show the card once, record no event
            ses[QUEUE_KEY] = {"n": n, "t": _now()}
            return _write_queue_card(n) if n else ""
        last = int(mark.get("n") or 0)
        if n == last:
            return ""
        if n == 0:
            ses[QUEUE_KEY] = {"n": 0, "t": _now()}
            from suite_activity_client import invalidate_resume_item

            invalidate_resume_item("baseball", QUEUE_RESUME_KEY)
            return "invalidate"
        if abs(n - last) < QUEUE_STEP and last != 0:
            return ""
        ses[QUEUE_KEY] = {"n": n, "t": _now()}
        from baseball_activity import _record

        _record("queue_updated", page=PAGE, metrics={"player_count": n, "previous_count": last, "cc_card_kind": "continue",
                                                    "workstream": "baseball_strategy"},
                summary=f"Global Queue now has {n} players", resume_key=QUEUE_RESUME_KEY,
                resume_title="Continue Global Queue", resume_subtitle=f"{n} player{'s' if n != 1 else ''} queued")
        return "event"
    except Exception:
        return ""


def _write_queue_card(n: int) -> str:
    try:
        from suite_deep_links import build_resume_action_url
        from suite_storage_supabase import upsert_resume_item

        upsert_resume_item("baseball", QUEUE_RESUME_KEY, title="Continue Global Queue",
                           subtitle=f"{n} player{'s' if n != 1 else ''} queued",
                           action_url=build_resume_action_url("baseball", resume_key=QUEUE_RESUME_KEY, page=PAGE, metrics={}))
        return "card"
    except Exception:
        return ""
