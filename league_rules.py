"""League rule changes in the Discussion Room: announced → proposed → under discussion → confirmed
(or withdrawn), with full history.

Every status change is an append-only ``rule`` event in the league's discussion store (never the league
document, which some league pushes overwrite wholesale — audit 2026-11-30), so the history can't be
lost or rewritten. Only the stored commissioner may record events; every member reads the rules and
discusses them in the room.

Two kinds of rule:
* ``house`` — a written league rule (e.g. "no trades after Aug 15"). Confirming records the league's
  agreement; the app has no setting for it, and the rule says so.
* ``lineup_slots`` — the league's official starting slots and roster size. Confirming calls the same
  commissioner setter as League settings (``save_league_lineup_format``), resets future weeks' saved
  lineups exactly as that page does, then RE-READS the stored Shared League and records the
  confirmation only if the stored lineup format now matches. A refused or silently failed push leaves
  the rule unconfirmed with the reason.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Callable, MutableMapping

import league_discussion as ld
from league_discussion_store import LeagueDiscussionStore, get_league_discussion_store, new_message

ANNOUNCED, PROPOSED, DISCUSSION, CONFIRMED, WITHDRAWN = "announced", "proposed", "under_discussion", "confirmed", "withdrawn"
LABELS = {ANNOUNCED: "Announced", PROPOSED: "Proposed", DISCUSSION: "Under discussion", CONFIRMED: "Officially confirmed",
          WITHDRAWN: "Withdrawn"}
HOUSE, LINEUP_SLOTS = "house", "lineup_slots"
KINDS = {HOUSE: "House rule (recorded; no app setting)", LINEUP_SLOTS: "Lineup slots (updates the league's settings)"}
# Which status a rule may move to from its current one (None = a new rule).
ALLOWED = {
    None: {ANNOUNCED, PROPOSED},
    ANNOUNCED: {PROPOSED, WITHDRAWN},
    PROPOSED: {DISCUSSION, CONFIRMED, WITHDRAWN},
    DISCUSSION: {CONFIRMED, WITHDRAWN, PROPOSED},
    CONFIRMED: {PROPOSED},          # reopen a confirmed rule as a new proposal (history keeps the old one)
    WITHDRAWN: {PROPOSED},
}
TITLE_MAX, TEXT_MAX = 80, 450  # an event (JSON) must fit the 1000-character message body

Applier = Callable[[MutableMapping[str, Any], dict[str, Any], ld.RoomAccess], tuple[bool, str]]


def rule_states(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fold the room's rule events into rules (current status + history), newest change first."""
    rules: dict[str, dict[str, Any]] = {}
    for row in sorted(rows, key=lambda r: int(r.get("seq") or 0)):
        if row.get("kind") != "rule" or row.get("deleted_at"):
            continue
        try:
            ev = json.loads(str(row.get("body") or ""))
        except ValueError:
            continue
        rid, status = str(ev.get("rule_id") or ""), str(ev.get("status") or "")
        if not rid or status not in LABELS:
            continue
        rule = rules.get(rid)
        current = rule["status"] if rule else None
        if status not in ALLOWED.get(current, set()):
            continue  # an out-of-order event can't skip the workflow
        if rule is None:
            rule = rules[rid] = {"rule_id": rid, "title": "", "text": "", "kind": HOUSE, "config": {},
                                 "status": None, "history": []}
        rule["title"] = str(ev.get("title") or rule["title"])[:TITLE_MAX]
        rule["text"] = str(ev.get("text") or rule["text"])[:TEXT_MAX]
        if ev.get("kind") in KINDS:
            rule["kind"] = ev["kind"]
        if isinstance(ev.get("config"), dict):
            rule["config"] = ev["config"]
        rule["status"] = status
        rule["updated_at"] = str(row.get("created_at") or "")
        rule["history"].append({"status": status, "by": str(row.get("sender_name") or ""), "at": rule["updated_at"],
                                "note": str(ev.get("note") or "")[:200], "applied": ev.get("applied")})
    return sorted(rules.values(), key=lambda r: r.get("updated_at") or "", reverse=True)


def lineup_config(slots: list[str], roster_capacity: int) -> tuple[dict[str, Any] | None, str]:
    """Validated lineup-slots config, or (None, why) — the same count rule as League settings."""
    try:
        from fantasy_league_lineup_format import PICKABLE_POSITIONS

        valid = {code for code, _label in PICKABLE_POSITIONS}  # exactly what League settings offers
    except ImportError:
        valid = {"C", "1B", "2B", "3B", "SS", "OF", "UTIL"}
    clean = [str(s).strip().upper() for s in slots or [] if str(s).strip()]
    bad = [s for s in clean if s not in valid]
    if not clean:
        return None, "Choose at least one starting slot."
    if bad:
        return None, f"Unknown starting slot(s): {', '.join(bad)}."
    try:
        cap = int(roster_capacity)
    except (TypeError, ValueError):
        return None, "Roster size must be a number."
    try:
        from fantasy_roster_validation import validate_commissioner_lineup_slot_count

        check = validate_commissioner_lineup_slot_count(starter_count=len(clean), drafted_roster_size=cap)
        if not check.get("ok"):
            return None, str(check.get("error") or "Invalid lineup format.")
    except ImportError:
        if cap < len(clean):
            return None, "Roster size can't be smaller than the number of starters."
    return {"lineup_slots": clean, "roster_capacity": cap}, ""


def stored_lineup(league_id: str) -> dict[str, Any]:
    """The lineup format in the STORED Shared League (fresh read, no cache)."""
    try:
        from fantasy_shared_league_store import get_shared_league_store

        doc = get_shared_league_store().load(league_id) or {}
    except Exception:
        return {}
    fmt = ((doc.get("roster_settings") or {}).get("lineup_format") or {}) if isinstance(doc, dict) else {}
    return {"lineup_slots": [str(s) for s in fmt.get("lineup_slots") or []],
            "roster_capacity": int(fmt.get("roster_capacity") or 0)}


def apply_lineup_slots(session: MutableMapping[str, Any], config: dict[str, Any], access: ld.RoomAccess) -> tuple[bool, str]:
    """Apply through the canonical commissioner setter, then verify the stored league changed."""
    try:
        from fantasy_league_context import get_active_league_context
        from fantasy_league_identity import resolve_canonical_league_id
        from fantasy_league_lineup_format import (
            clear_saved_lineup_assignments_for_format_change,
            configuration_source_for_context,
            save_league_lineup_format,
        )
    except ImportError:
        return False, "League settings are unavailable in this build."
    context = get_active_league_context(session)
    if str(resolve_canonical_league_id(context) or "") != access.league_id:
        return False, "Make this league your active league (Saved Draft Library → Set active), then confirm again."
    result = save_league_lineup_format(
        session, lineup_slots=list(config["lineup_slots"]), roster_capacity=int(config["roster_capacity"]),
        configured_by=access.display_name or "commissioner",
        configuration_source=configuration_source_for_context(context))
    if not result.get("ok"):
        return False, "; ".join(result.get("errors") or ["The league settings refused the change."])
    clear_saved_lineup_assignments_for_format_change(session)  # same as editing the format on League settings
    stored = stored_lineup(access.league_id)
    if stored.get("lineup_slots") != list(config["lineup_slots"]) or stored.get("roster_capacity") != int(config["roster_capacity"]):
        return False, ("Saved on this device, but the league's stored settings didn't update, so the rule is NOT "
                       "confirmed. Try again; if it keeps failing, the shared league may have changed elsewhere.")
    return True, ""


def record(session: MutableMapping[str, Any], *, status: str, rule_id: str = "", title: str = "", text: str = "",
           note: str = "", kind: str = HOUSE, config: dict[str, Any] | None = None,
           store: LeagueDiscussionStore | None = None, access: ld.RoomAccess | None = None,
           current_rules: list[dict[str, Any]] | None = None, apply: Applier | None = None) -> tuple[bool, str, str]:
    """Commissioner only: start a rule or move it to ``status``. Returns (ok, message, rule_id)."""
    access = access or ld.resolve_room(session)
    if not access.ok:
        return False, access.reason, ""
    if not access.is_commissioner:
        return False, "Only the commissioner can change league rules. Discuss it in the room instead.", ""
    if status not in LABELS:
        return False, "Unknown rule status.", ""
    store = store or get_league_discussion_store()
    if current_rules is None:
        current_rules = rule_states(store.fetch(access.league_id, access.viewer_ids, after_seq=0, limit=500))
    current = next((r for r in current_rules if r["rule_id"] == rule_id), None) if rule_id else None
    if rule_id and current is None:
        return False, "That rule doesn't exist.", ""
    if status not in ALLOWED.get(current["status"] if current else None, set()):
        frm = LABELS.get(current["status"], "new") if current else "new"
        return False, f"A {frm.lower()} rule can't become {LABELS[status].lower()}.", ""
    kind = (current or {}).get("kind") or kind
    if kind not in KINDS:
        return False, "Unknown rule type.", ""
    cfg = dict((current or {}).get("config") or config or {})
    if kind == LINEUP_SLOTS:
        cfg, why = lineup_config(cfg.get("lineup_slots") or [], cfg.get("roster_capacity") or 0)
        if cfg is None:
            return False, why, ""
        title = title or "Lineup slots"
        text = text or (f"Starting slots: {', '.join(cfg['lineup_slots'])}; roster size {cfg['roster_capacity']}. "
                        "Confirming changes the league's lineup format and resets saved lineups for future weeks.")
    title = (title or (current or {}).get("title") or "").strip()[:TITLE_MAX]
    text = (text or (current or {}).get("text") or "").strip()[:TEXT_MAX]
    if not title or not text:
        return False, "A rule needs a title and the rule itself.", ""
    applied = None
    if status == CONFIRMED and kind == LINEUP_SLOTS:
        ok, why = (apply or apply_lineup_slots)(session, cfg, access)
        if not ok:
            return False, why, ""
        applied = {"setting": "lineup_format", "verified": True, **cfg}
    rid = rule_id or uuid.uuid4().hex[:12]
    event = {"rule_id": rid, "status": status, "title": title, "text": text, "kind": kind, "config": cfg,
             "note": note.strip()[:100]}
    if applied:
        event["applied"] = applied
    if len(json.dumps(event, separators=(",", ":"))) > 1000:
        return False, "That rule is too long to record; shorten the text.", ""
    msg = new_message(league_id=access.league_id, sender_id=access.member_id, sender_name=access.display_name,
                      sender_team=access.team, body=json.dumps(event, separators=(",", ":")), kind="rule")
    try:
        store.append(msg)
    except Exception as exc:
        if applied:
            return False, (f"The league's settings were updated, but the confirmation wasn't recorded "
                           f"({type(exc).__name__}). Press Confirm again to record it."), ""
        return False, f"Not saved ({type(exc).__name__}). Try again.", ""
    if status in (ANNOUNCED, CONFIRMED):
        # Everyone sees it pinned too.
        ld.post(session, f"League rule {LABELS[status].lower()}: {title} — {text}", announcement=True,
                store=store, access=access)
    return True, "", rid
