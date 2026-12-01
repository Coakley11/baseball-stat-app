"""League rule changes in the Discussion Room: announced → proposed → under discussion → confirmed
(or withdrawn), with full history.

Every status change is an append-only ``rule`` event in the league's discussion store (never the league
document, which some league pushes overwrite wholesale — audit 2026-11-30), so the history can't be
lost or rewritten. Only the stored commissioner may record events; every member can read the rules
and discuss them in the room. A confirmed rule is a league house rule; changing the league's stored
settings (e.g. lineup slots) is still done with the existing commissioner settings, which this links to.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, MutableMapping

import league_discussion as ld
from league_discussion_store import LeagueDiscussionStore, get_league_discussion_store, new_message

ANNOUNCED, PROPOSED, DISCUSSION, CONFIRMED, WITHDRAWN = "announced", "proposed", "under_discussion", "confirmed", "withdrawn"
LABELS = {ANNOUNCED: "Announced", PROPOSED: "Proposed", DISCUSSION: "Under discussion", CONFIRMED: "Officially confirmed",
          WITHDRAWN: "Withdrawn"}
# Which status a rule may move to from its current one (None = a new rule).
ALLOWED = {
    None: {ANNOUNCED, PROPOSED},
    ANNOUNCED: {PROPOSED, WITHDRAWN},
    PROPOSED: {DISCUSSION, CONFIRMED, WITHDRAWN},
    DISCUSSION: {CONFIRMED, WITHDRAWN, PROPOSED},
    CONFIRMED: {PROPOSED},          # reopen a confirmed rule as a new proposal (history keeps the old one)
    WITHDRAWN: {PROPOSED},
}
TITLE_MAX, TEXT_MAX = 80, 600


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
            rule = rules[rid] = {"rule_id": rid, "title": "", "text": "", "status": None, "history": []}
        rule["title"] = str(ev.get("title") or rule["title"])[:TITLE_MAX]
        rule["text"] = str(ev.get("text") or rule["text"])[:TEXT_MAX]
        rule["status"] = status
        rule["updated_at"] = str(row.get("created_at") or "")
        rule["history"].append({"status": status, "by": str(row.get("sender_name") or ""), "at": rule["updated_at"],
                                "note": str(ev.get("note") or "")[:200]})
    return sorted(rules.values(), key=lambda r: r.get("updated_at") or "", reverse=True)


def record(session: MutableMapping[str, Any], *, status: str, rule_id: str = "", title: str = "", text: str = "",
           note: str = "", store: LeagueDiscussionStore | None = None, access: ld.RoomAccess | None = None,
           current_rules: list[dict[str, Any]] | None = None) -> tuple[bool, str, str]:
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
        current_rules = rule_states(store.fetch(access.league_id, access.viewer_ids, after_seq=0, limit=200))
    current = next((r for r in current_rules if r["rule_id"] == rule_id), None) if rule_id else None
    if rule_id and current is None:
        return False, "That rule doesn't exist.", ""
    if status not in ALLOWED.get(current["status"] if current else None, set()):
        frm = LABELS.get(current["status"], "new") if current else "new"
        return False, f"A {frm.lower()} rule can't become {LABELS[status].lower()}.", ""
    title = (title or (current or {}).get("title") or "").strip()[:TITLE_MAX]
    text = (text or (current or {}).get("text") or "").strip()[:TEXT_MAX]
    if not title or not text:
        return False, "A rule needs a title and the rule itself.", ""
    rid = rule_id or uuid.uuid4().hex[:12]
    body = json.dumps({"rule_id": rid, "status": status, "title": title, "text": text, "note": note.strip()[:200]},
                      separators=(",", ":"))
    msg = new_message(league_id=access.league_id, sender_id=access.member_id, sender_name=access.display_name,
                      sender_team=access.team, body=body, kind="rule")
    try:
        store.append(msg)
    except Exception as exc:
        return False, f"Not saved ({type(exc).__name__}). Try again.", ""
    if status in (ANNOUNCED, CONFIRMED):
        # Everyone sees it pinned too.
        ld.post(session, f"League rule {LABELS[status].lower()}: {title} — {text}", announcement=True,
                store=store, access=access)
    return True, "", rid
