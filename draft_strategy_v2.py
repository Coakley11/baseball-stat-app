"""Saved Draft Strategy v2: each strategy is its own editable queue (Pro). S1: store only, not wired.

A v2 strategy is a superset of v1 (draft_strategy_store): the same ``draft_strategy`` item type
and key (the strategy id), and the v1 fields kept as a mirror, so v1 readers (``players`` in rank
order, ``name``, ``approach``, ``context``) still work and Load into queue is unchanged::

    {schema_version: 2, id, name, created_at, updated_at, revision: int, approach,
     queue: [{name, player_id, position, team, added_at, source}],     # the strategy's own queue
     players: [{rank, name, player_id, position, note}],                # v1 mirror of queue + notes
     notes: {player_key: {items: [{id, text, at, updated_at, source: user | ami_confirmed}],  # the player's notes
                          text, updated_at, source}},                   # derived from items, for older readers
     pins: [player_key], priorities: {}, preferences: {}, settings: {},
     context: {}, explanations: [str],
     provenance: {migrated_from, migrated_at, created_from},
     edits: [{rev, at, ops: [{op, ...}], actor}]}                       # last 50

Rules:
- ``upgrade`` turns any v1 row into v2 in memory; it is idempotent and never writes. A v1 row is
  only written as v2 by ``save_strategy_v2`` after the user's first edit, and a one-time backup of
  the v1 row (item type ``draft_strategy_v1_backup``, same key) is stored first.
- Edit operations are pure: each returns a new dict with ``revision`` + 1, an ``edits`` entry and
  the ``players`` mirror rebuilt. ``updated_at`` only changes when the strategy is saved.
- ``save_strategy_v2`` re-reads the stored row fresh and refuses (StrategyError) when its revision
  or ``updated_at`` differs from the base the edits started from: no silent overwrite. An older
  release that edits a v2 row through the v1 fields changes ``updated_at`` without bumping the
  revision; ``upgrade`` then rebuilds the queue from the edited mirror.
- Nothing here reads or writes the global working queue (``draft_queue`` and its mirrors).
- Access is draft_strategy_store's: signed-out guests are refused, and the
  ``draft_strategy_library`` capability (Pro when enforced) is required for every stored call.
"""

from __future__ import annotations

import copy
import json
from typing import Any, Callable

import draft_strategy_store as store
from draft_strategy_store import StrategyError

SCHEMA_VERSION = 2
ITEM_TYPE = store.ITEM_TYPE
BACKUP_ITEM_TYPE = "draft_strategy_v1_backup"
RESEARCH_ITEM_TYPE = "draft_strategy_research"
# 300 players with a full-length note on every one is ~370 KB (notes are kept twice: in ``notes`` and
# in the v1 ``players`` mirror); a typical 300-player strategy with notes on a third is ~190 KB.
# Measured on a 227 KB strategy: one edit ~13 ms, JSON encode ~2 ms. These caps only refuse growth:
# a stored strategy that is already larger still loads, edits that shrink it still save, and
# nothing is ever trimmed on read or save.
MAX_BYTES = 512 * 1024
QUEUE_MAX = 300
NOTE_MAX = 500
NOTES_PER_PLAYER = 20
PINS_MAX = 25
EDITS_MAX = 50
RESEARCH_MAX = 100
RESEARCH_TEXT_MAX = 1000
TRASH_ITEM_TYPE = "draft_strategy_trash"
RECOVERY_DAYS = 30
ID_OK, ID_AMBIGUOUS = "ok", "ambiguous"
NOTE_SOURCES = ("user", "ami_confirmed")
_SOURCE_MAX = 40
_PREF_KEY_MAX = 40


# --- pure model ------------------------------------------------------------------------------


def player_key(name: Any) -> str:
    """The key notes and pins use: the same as draft_queue_modes (trimmed, lower case)."""
    return str(name or "").strip().lower()


def _text(value: Any, limit: int = 200) -> str:
    return str(value if value is not None else "").strip()[:limit]


def _entry(raw: Any, *, added_at: str, source: str) -> dict[str, str] | None:
    if isinstance(raw, str):
        raw = {"name": raw}
    if not isinstance(raw, dict):
        return None
    name = " ".join(str(raw.get("name") or "").split())
    if not name:
        return None
    return {
        "name": name,
        "player_id": _text(raw.get("player_id"), 40),
        "position": _text(raw.get("position"), 20),
        "team": _text(raw.get("team"), 20),
        "added_at": _text(raw.get("added_at"), 40) or added_at,
        "source": _text(raw.get("source"), _SOURCE_MAX) or source,
        # Stable MLBAM id when it resolved unambiguously offline (draft_strategy_ids); "" otherwise.
        "mlbam_id": _text(raw.get("mlbam_id"), 20),
        "id_status": _text(raw.get("id_status"), 20),
    }


def _ranked(players: Any) -> list[dict[str, Any]]:
    rows = [p for p in players or [] if isinstance(p, dict) and str(p.get("name") or "").strip()]

    def rank(p: dict[str, Any]) -> int:
        try:
            return int(p.get("rank") or 0)
        except (TypeError, ValueError):
            return 0

    return sorted(rows, key=rank)  # stable: ties keep their stored order


def _from_v1(row: dict[str, Any]) -> dict[str, Any]:
    stamp = str(row.get("created_at") or row.get("updated_at") or "")
    noted = str(row.get("updated_at") or stamp)
    players = _ranked(row.get("players"))
    out = copy.deepcopy(row)
    out.update({
        "schema_version": SCHEMA_VERSION,
        "revision": 0,
        "queue": [e for e in (_entry(p, added_at=stamp, source="v1") for p in players) if e],
        "notes": {player_key(p["name"]): {"text": str(p.get("note")).strip(), "updated_at": noted, "source": "user"}
                  for p in players if str(p.get("note") or "").strip()},
        "pins": [], "priorities": {}, "preferences": {}, "settings": {},
        # migrated_at is filled in when the upgraded row is first saved (upgrade itself stays pure).
        "provenance": {"migrated_from": 1, "migrated_at": None, "created_from": "v1_snapshot"},
        "edits": [],
    })
    return out


def _mirror(s: dict[str, Any]) -> list[dict[str, Any]]:
    notes = s.get("notes") or {}
    return [{"rank": i, "name": e["name"], "player_id": e["player_id"], "position": e["position"],
             "note": str((notes.get(player_key(e["name"])) or {}).get("text") or "")}
            for i, e in enumerate(s.get("queue") or [], start=1)]


def _reconcile_mirror(s: dict[str, Any], raw_players: Any) -> None:
    """An older release edits a v2 row through its v1 ``players``; adopt those edits."""
    if not isinstance(raw_players, list):
        return
    mirror = _ranked(raw_players)
    stamp = str(s.get("updated_at") or "")
    if [player_key(p["name"]) for p in mirror] != [player_key(e["name"]) for e in s["queue"]]:
        by_key = {player_key(e["name"]): e for e in s["queue"]}
        rebuilt = []
        for p in mirror:
            fresh = _entry(p, added_at=stamp, source="v1_writer")
            if not fresh:
                continue
            old = by_key.get(player_key(fresh["name"]))
            if old:
                fresh = {**old, "player_id": old["player_id"] or fresh["player_id"],
                         "position": old["position"] or fresh["position"]}
            rebuilt.append(fresh)
        s["queue"] = _dedupe(rebuilt)
    for p in mirror:
        text = str(p.get("note") or "").strip()
        key = player_key(p.get("name"))
        if text and text != str((s["notes"].get(key) or {}).get("text") or ""):
            s["notes"][key] = _note_record([_note_item(text, at=stamp)], (s["notes"].get(key) or {}).get("mlbam_id"))


def _dedupe(entries: list[dict[str, str]]) -> list[dict[str, str]]:
    seen, out = set(), []
    for e in entries:
        k = player_key(e["name"])
        if k not in seen:
            seen.add(k)
            out.append(e)
    return out


def _note_item(text: str, *, at: str, source: str = "user", updated_at: str = "", note_id: str = "") -> dict[str, str]:
    # A note from before several were possible has no id; "n1" is stable, so upgrade stays pure and repeatable.
    return {"id": note_id or "n1", "text": text, "at": at, "updated_at": updated_at or at,
            "source": source if source in NOTE_SOURCES else "user"}


def _note_record(items: list[dict[str, str]], mlbam_id: Any = None) -> dict[str, Any]:
    """One player's notes. ``items`` is the only original; text, time and source are derived from it for code (and
    older releases) that know one note per player, so nothing written there is lost either."""
    newest = max(reversed(items), key=lambda n: n["updated_at"])  # on a tie, the one added last
    rec: dict[str, Any] = {"items": items, "text": "\n".join(n["text"] for n in items), "updated_at": newest["updated_at"],
                           "source": newest["source"]}
    if str(mlbam_id or "").strip():
        rec["mlbam_id"] = str(mlbam_id).strip()[:20]
    return rec


def _clean_notes(raw: Any) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for k, v in (raw or {}).items() if isinstance(raw, dict) else ():
        if isinstance(v, str):
            v = {"text": v}
        if not isinstance(v, dict):
            continue
        # Stored text is never trimmed (NOTE_MAX applies to new notes only).
        key, text, at = player_key(k), str(v.get("text") or "").strip(), str(v.get("updated_at") or "")
        items: list[dict[str, str]] = []
        for n in v.get("items") if isinstance(v.get("items"), list) else ():
            if not isinstance(n, dict) or not str(n.get("text") or "").strip():
                continue
            nid = _text(n.get("id"), 20)
            if not nid or nid in {i["id"] for i in items}:
                nid = next(f"n{c}" for c in range(1, 10_000) if f"n{c}" not in {i["id"] for i in items})
            items.append(_note_item(str(n["text"]).strip(), at=str(n.get("at") or at), source=str(n.get("source") or ""),
                                    updated_at=str(n.get("updated_at") or ""), note_id=nid))
        if not items and text:
            items = [_note_item(text, at=at, source=str(v.get("source") or ""))]
        if key and items:
            out[key] = _note_record(items, v.get("mlbam_id"))
    return out


def upgrade(row: dict[str, Any]) -> dict[str, Any]:
    """Any stored strategy (v1 or v2) as a normalized v2 dict. Pure, idempotent, never writes."""
    if not isinstance(row, dict) or not row.get("id"):
        raise StrategyError("That strategy no longer exists.")
    s = _from_v1(row) if store._schema_version(row) < SCHEMA_VERSION else copy.deepcopy(row)
    s["schema_version"] = max(store._schema_version(s), SCHEMA_VERSION)  # a newer row keeps its version
    s["id"] = str(s["id"])
    s["name"] = " ".join(str(s.get("name") or "").split())[:store.NAME_MAX]
    s["approach"] = s.get("approach") if s.get("approach") in store.APPROACHES else "balanced"
    try:
        s["revision"] = max(0, int(s.get("revision") or 0))
    except (TypeError, ValueError):
        s["revision"] = 0
    for key in ("created_at", "updated_at"):
        s[key] = str(s.get(key) or "")
    stamp = s["created_at"] or s["updated_at"]
    s["queue"] = _dedupe([e for e in (_entry(q, added_at=stamp, source="v1") for q in s.get("queue") or []) if e])
    s["notes"] = _clean_notes(s.get("notes"))
    _reconcile_mirror(s, row.get("players"))
    queued = {player_key(e["name"]) for e in s["queue"]}
    pins: list[str] = []
    for p in s.get("pins") or []:
        k = player_key(p)
        if k in queued and k not in pins:
            pins.append(k)
    s["pins"] = pins  # never trimmed on read; PINS_MAX only refuses new pins
    for key in ("priorities", "preferences", "settings", "context"):
        s[key] = s.get(key) if isinstance(s.get(key), dict) else {}
    s["explanations"] = [str(x) for x in s.get("explanations") or []][:20] if isinstance(s.get("explanations"), list) else []
    prov = s.get("provenance") if isinstance(s.get("provenance"), dict) else {}
    s["provenance"] = {"migrated_from": None, "migrated_at": None, "created_from": None, **prov}
    s["edits"] = [e for e in s.get("edits") or [] if isinstance(e, dict)][-EDITS_MAX:] if isinstance(s.get("edits"), list) else []
    s["players"] = _mirror(s)
    return s


def note_for(strategy: dict[str, Any], name: Any, mlbam_id: Any = None) -> dict[str, str] | None:
    """A player's note: by stable MLBAM id first (survives a name change), then by name key."""
    notes = strategy.get("notes") or {}
    mid = str(mlbam_id or "").strip()
    if mid:
        for note in notes.values():
            if isinstance(note, dict) and str(note.get("mlbam_id") or "") == mid:
                return note
    note = notes.get(player_key(name))
    return note if isinstance(note, dict) else None


def notes_of(strategy: dict[str, Any], name: Any, mlbam_id: Any = None) -> list[dict[str, str]]:
    """Every note on a player, oldest first (the list both Queue and Notes & research show)."""
    rec = note_for(strategy, name, mlbam_id)
    if not rec:
        return []
    return list(_clean_notes({"x": rec}).get("x", {}).get("items") or [])


def note_count(strategy: dict[str, Any]) -> int:
    return sum(len(r["items"]) for r in _clean_notes(strategy.get("notes")).values())


def encoded_size(s: dict[str, Any]) -> int:
    return len(json.dumps(s, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8"))


def check_size(s: dict[str, Any], what: str = "This strategy", *, before: dict[str, Any] | None = None) -> None:
    """Refuse a strategy over MAX_BYTES, unless it is no larger than ``before`` (an existing large
    strategy may still be reordered, trimmed or renamed; only growth past the cap is refused)."""
    size = encoded_size(s)
    if size > MAX_BYTES and (before is None or size > encoded_size(before)):
        raise StrategyError(f"{what} is too large to save ({size // 1024 + 1} KB; the limit is "
                            f"{MAX_BYTES // 1024} KB). Remove some players or shorten notes.")


def new_strategy(name: str, *, approach: str = "balanced", queue: list[Any] | None = None,
                 created_from: str = "blank", context: dict[str, Any] | None = None, at: str | None = None,
                 strategy_id: str | None = None) -> dict[str, Any]:
    """A new, unsaved v2 strategy (save it with ``save_strategy_v2(..., base_revision=None)``)."""
    import uuid

    at = at or store._now()
    clean = " ".join(str(name or "").split())[:store.NAME_MAX]
    if not clean:
        raise StrategyError("Give the strategy a name.")
    entries = _dedupe([e for e in (_entry(q, added_at=at, source="user") for q in queue or []) if e])
    if len(entries) > QUEUE_MAX:
        raise StrategyError(f"A strategy can hold up to {QUEUE_MAX} players.")
    return upgrade({
        "schema_version": SCHEMA_VERSION, "id": strategy_id or uuid.uuid4().hex[:12], "name": clean,
        "approach": approach, "queue": entries, "context": copy.deepcopy(context or {}),
        "created_at": at, "updated_at": at, "revision": 0,
        "provenance": {"migrated_from": None, "migrated_at": None, "created_from": _text(created_from, _SOURCE_MAX)},
    })


# --- edit operations (pure) ---------------------------------------------------------------------


def _apply(strategy: dict[str, Any], op: dict[str, Any], mutate: Callable[[dict[str, Any]], None], *,
           actor: str, at: str | None) -> dict[str, Any]:
    before = upgrade(strategy)
    s = copy.deepcopy(before)
    mutate(s)
    s["players"] = _mirror(s)
    if s == before:
        return before  # nothing changed: no new revision
    s["revision"] = before["revision"] + 1
    s["edits"] = (s["edits"] + [{"rev": s["revision"], "at": at or store._now(), "ops": [op],
                                 "actor": _text(actor, _SOURCE_MAX) or "user"}])[-EDITS_MAX:]
    check_size(s, before=before)
    return s


def _index(s: dict[str, Any], name: Any) -> int:
    key = player_key(name)
    for i, e in enumerate(s["queue"]):
        if player_key(e["name"]) == key:
            return i
    raise StrategyError(f"{_text(name, 80) or 'That player'} is not in this strategy.")


def move(strategy: dict[str, Any], name: str, to_index: int, *, actor: str = "user",
         at: str | None = None) -> dict[str, Any]:
    """Move a player to ``to_index`` (0 = top; clamped to the queue)."""
    def m(s: dict[str, Any]) -> None:
        i = _index(s, name)
        entry = s["queue"].pop(i)
        s["queue"].insert(max(0, min(int(to_index), len(s["queue"]))), entry)

    return _apply(strategy, {"op": "move", "player": player_key(name), "to": int(to_index)}, m, actor=actor, at=at)


def insert(strategy: dict[str, Any], player: Any, index: int | None = None, *, source: str = "user",
           actor: str = "user", at: str | None = None) -> dict[str, Any]:
    """Add a player (a name or ``{name, player_id, position, team}``) at ``index`` (default: the end)."""
    stamp = at or store._now()
    entry = _entry(player, added_at=stamp, source=source)
    if not entry:
        raise StrategyError("Choose a player to add.")
    key = player_key(entry["name"])

    def m(s: dict[str, Any]) -> None:
        if any(player_key(e["name"]) == key for e in s["queue"]):
            raise StrategyError(f"{entry['name']} is already in this strategy.")
        if len(s["queue"]) >= QUEUE_MAX:
            raise StrategyError(f"A strategy can hold up to {QUEUE_MAX} players.")
        pos = len(s["queue"]) if index is None else max(0, min(int(index), len(s["queue"])))
        s["queue"].insert(pos, entry)

    return _apply(strategy, {"op": "insert", "player": key, "at": index}, m, actor=actor, at=stamp)


def remove(strategy: dict[str, Any], name: str, *, actor: str = "user", at: str | None = None) -> dict[str, Any]:
    """Take a player off this strategy's queue (and its pins). Research notes are kept."""
    def m(s: dict[str, Any]) -> None:
        s["queue"].pop(_index(s, name))
        s["pins"] = [p for p in s["pins"] if p != player_key(name)]

    return _apply(strategy, {"op": "remove", "player": player_key(name)}, m, actor=actor, at=at)


def replace_queue(strategy: dict[str, Any], players: list[Any], *, context: dict[str, Any] | None = None,
                  actor: str = "user", at: str | None = None) -> dict[str, Any]:
    """Replace the whole queue (Update from queue). Entries already present keep their history."""
    stamp = at or store._now()
    entries = _dedupe([e for e in (_entry(p, added_at=stamp, source="working_queue") for p in players or []) if e])
    if not entries:
        raise StrategyError("Your queue is empty; the strategy was not changed.")
    if len(entries) > QUEUE_MAX:
        raise StrategyError(f"A strategy can hold up to {QUEUE_MAX} players.")

    def m(s: dict[str, Any]) -> None:
        old = {player_key(e["name"]): e for e in s["queue"]}
        merged = []
        for e in entries:
            prev = old.get(player_key(e["name"]))
            merged.append({**e, "added_at": prev["added_at"], "source": prev["source"]} if prev else e)
        s["queue"] = merged
        queued = {player_key(e["name"]) for e in merged}
        s["pins"] = [p for p in s["pins"] if p in queued]
        if context is not None:
            s["context"] = copy.deepcopy(context)

    return _apply(strategy, {"op": "replace_queue", "count": len(entries)}, m, actor=actor, at=stamp)


def set_note(strategy: dict[str, Any], name: str, text: str, *, source: str = "user", actor: str = "user",
             at: str | None = None) -> dict[str, Any]:
    """Replace everything noted on a player with one note (or, with empty text, remove it all). To keep what is there
    use ``add_note``, ``edit_note`` or ``delete_note``."""
    key, body = player_key(name), str(text or "").strip()
    if not key:
        raise StrategyError("Choose a player for the note.")
    if source not in NOTE_SOURCES:
        raise StrategyError("Unknown note source.")
    if len(body) > NOTE_MAX:
        raise StrategyError(f"Notes can be up to {NOTE_MAX} characters.")
    stamp = at or store._now()

    def m(s: dict[str, Any]) -> None:
        if not body:
            s["notes"].pop(key, None)
        elif (s["notes"].get(key) or {}).get("text") != body or s["notes"][key].get("source") != source:
            s["notes"][key] = _note_record([_note_item(body, at=stamp, source=source)], _stable_id(s, key))

    return _apply(strategy, {"op": "set_note", "player": key, "source": source}, m, actor=actor, at=stamp)


def _stable_id(s: dict[str, Any], key: str) -> str:
    entry = next((e for e in s["queue"] if player_key(e["name"]) == key), None) or {}
    if entry.get("mlbam_id") and entry.get("id_status") == ID_OK:
        return entry["mlbam_id"]
    return str((s["notes"].get(key) or {}).get("mlbam_id") or "")


def _note_body(name: Any, text: Any) -> tuple[str, str]:
    key, body = player_key(name), str(text or "").strip()
    if not key:
        raise StrategyError("Choose a player for the note.")
    if not body:
        raise StrategyError("Write the note first.")
    if len(body) > NOTE_MAX:
        raise StrategyError(f"Notes can be up to {NOTE_MAX} characters.")
    return key, body


def _note_key(s: dict[str, Any], name: Any) -> str:
    """Where this player's notes are kept (also after a name change, through his stable id)."""
    key = player_key(name)
    entry = next((e for e in s["queue"] if player_key(e["name"]) == key), None) or {}
    rec = note_for(s, name, entry.get("mlbam_id"))
    return next((k for k, r in s["notes"].items() if r is rec), key)


def add_note(strategy: dict[str, Any], name: str, text: str, *, source: str = "user", actor: str = "user",
             at: str | None = None) -> dict[str, Any]:
    """Add one more note on a player; the earlier ones stay. The same words twice are kept once."""
    import uuid

    key, body = _note_body(name, text)
    if source not in NOTE_SOURCES:
        raise StrategyError("Unknown note source.")
    stamp = at or store._now()

    def m(s: dict[str, Any]) -> None:
        where = _note_key(s, name)
        items = list((s["notes"].get(where) or {}).get("items") or [])
        if any(n["text"] == body for n in items):
            return
        if len(items) >= NOTES_PER_PLAYER:
            raise StrategyError(f"A player can have up to {NOTES_PER_PLAYER} notes. Delete one first.")
        items.append(_note_item(body, at=stamp, source=source, note_id=uuid.uuid4().hex[:8]))
        s["notes"][where] = _note_record(items, _stable_id(s, key))

    return _apply(strategy, {"op": "add_note", "player": key, "source": source}, m, actor=actor, at=stamp)


def edit_note(strategy: dict[str, Any], name: str, note_id: str, text: str, *, actor: str = "user",
              at: str | None = None) -> dict[str, Any]:
    """Change one note; every other note on the player stays as it is."""
    key, body = _note_body(name, text)
    stamp = at or store._now()

    def m(s: dict[str, Any]) -> None:
        where = _note_key(s, name)
        items = list((s["notes"].get(where) or {}).get("items") or [])
        if not any(n["id"] == note_id for n in items):
            raise StrategyError("That note no longer exists.")
        s["notes"][where] = _note_record(
            [{**n, "text": body, "updated_at": stamp, "source": "user"} if n["id"] == note_id and n["text"] != body else n
             for n in items], _stable_id(s, key))

    return _apply(strategy, {"op": "edit_note", "player": key}, m, actor=actor, at=stamp)


def delete_note(strategy: dict[str, Any], name: str, note_id: str, *, actor: str = "user",
                at: str | None = None) -> dict[str, Any]:
    """Delete one note; every other note on the player stays."""
    key = player_key(name)

    def m(s: dict[str, Any]) -> None:
        where = _note_key(s, name)
        items = list((s["notes"].get(where) or {}).get("items") or [])
        left = [n for n in items if n["id"] != note_id]
        if len(left) == len(items):
            raise StrategyError("That note no longer exists.")
        if left:
            s["notes"][where] = _note_record(left, _stable_id(s, key))
        else:
            s["notes"].pop(where, None)

    return _apply(strategy, {"op": "delete_note", "player": key}, m, actor=actor, at=at)


def pin(strategy: dict[str, Any], name: str, *, actor: str = "user", at: str | None = None) -> dict[str, Any]:
    def m(s: dict[str, Any]) -> None:
        key = player_key(s["queue"][_index(s, name)]["name"])
        if key not in s["pins"]:
            if len(s["pins"]) >= PINS_MAX:
                raise StrategyError(f"You can pin up to {PINS_MAX} players.")
            s["pins"].append(key)

    return _apply(strategy, {"op": "pin", "player": player_key(name)}, m, actor=actor, at=at)


def unpin(strategy: dict[str, Any], name: str, *, actor: str = "user", at: str | None = None) -> dict[str, Any]:
    def m(s: dict[str, Any]) -> None:
        s["pins"] = [p for p in s["pins"] if p != player_key(name)]

    return _apply(strategy, {"op": "unpin", "player": player_key(name)}, m, actor=actor, at=at)


def _scalar_ok(v: Any) -> bool:
    if isinstance(v, (str, int, float, bool)):
        return True
    return isinstance(v, list) and len(v) <= 50 and all(isinstance(x, (str, int, float, bool)) for x in v)


def _merge_values(field: str, values: dict[str, Any]) -> Callable[[dict[str, Any]], None]:
    if not isinstance(values, dict):
        raise StrategyError(f"Strategy {field} must be a set of named values.")
    for k, v in values.items():
        if not isinstance(k, str) or not k.strip() or len(k) > _PREF_KEY_MAX:
            raise StrategyError(f"Strategy {field} names must be 1-{_PREF_KEY_MAX} characters.")
        if v is not None and not _scalar_ok(v):
            raise StrategyError(f"Strategy {field} values must be text, numbers, yes/no or short lists.")

    def m(s: dict[str, Any]) -> None:
        for k, v in values.items():
            if v is None:
                s[field].pop(k, None)
            else:
                s[field][k] = copy.deepcopy(v)

    return m


def set_settings(strategy: dict[str, Any], values: dict[str, Any], *, actor: str = "user",
                 at: str | None = None) -> dict[str, Any]:
    """Merge ``values`` into ``settings`` (a ``None`` value removes that setting)."""
    return _apply(strategy, {"op": "set_settings", "keys": sorted(values or {})},
                  _merge_values("settings", values), actor=actor, at=at)


def set_preferences(strategy: dict[str, Any], values: dict[str, Any], *, actor: str = "user",
                    at: str | None = None) -> dict[str, Any]:
    """Merge ``values`` into ``preferences`` (a ``None`` value removes that preference)."""
    return _apply(strategy, {"op": "set_preferences", "keys": sorted(values or {})},
                  _merge_values("preferences", values), actor=actor, at=at)


def set_approach(strategy: dict[str, Any], approach: str, *, actor: str = "user", at: str | None = None) -> dict[str, Any]:
    """The strategy's own ranking approach (what Adaptive uses when this strategy is a draft's plan)."""
    if approach not in store.APPROACHES:
        raise StrategyError("Choose one of the listed approaches.")

    def m(s: dict[str, Any]) -> None:
        s["approach"] = approach

    return _apply(strategy, {"op": "set_approach", "approach": approach}, m, actor=actor, at=at)


def rename(strategy: dict[str, Any], new_name: str, *, actor: str = "user", at: str | None = None) -> dict[str, Any]:
    clean = " ".join(str(new_name or "").split())[:store.NAME_MAX]
    if not clean:
        raise StrategyError("Give the strategy a name.")

    def m(s: dict[str, Any]) -> None:
        s["name"] = clean

    return _apply(strategy, {"op": "rename"}, m, actor=actor, at=at)


# --- storage ---------------------------------------------------------------------------------


def _fetch(backend: Any, key: str) -> dict[str, Any] | None:
    """The stored row read fresh (``fetch`` bypasses the per-session read cache)."""
    fetch = getattr(backend, "fetch", None)
    if callable(fetch):
        row = store._store_call(fetch, key)
    else:  # a backend without a single-row read
        row = next((r for r in store._store_call(backend.all) if isinstance(r, dict) and r.get("id") == key), None)
    return row if isinstance(row, dict) else None


def get_strategy_v2(session: dict[str, Any], strategy_id: str) -> dict[str, Any]:
    """A saved strategy as v2 (upgraded in memory; nothing is written). Edit it, then save it with
    ``base_revision=<its revision>``."""
    return upgrade(store.get_strategy(session, strategy_id))


def list_strategies_v2(session: dict[str, Any]) -> list[dict[str, Any]]:
    rows = [upgrade(s) for s in store.list_strategies(session)]
    try:  # working copies without unsaved edits (also read by AMI and the fit indicators) follow what is stored
        from draft_strategy_work import refresh_clean

        for row in rows:
            refresh_clean(session, row)
    except ImportError:
        pass
    return rows


def get_v1_backup(session: dict[str, Any], strategy_id: str) -> dict[str, Any] | None:
    """The v1 row as it was before its first v2 save (``{"backup_of", "backed_up_at", "strategy"}``)."""
    store._require_access(session)
    return _fetch(store._backend(BACKUP_ITEM_TYPE), strategy_id)


def save_strategy_v2(session: dict[str, Any], strategy: dict[str, Any], base_revision: int | None) -> dict[str, Any]:
    """Store an edited strategy; ``base_revision`` is the revision the edits started from.

    ``None`` saves a new strategy (refused if its id exists). Otherwise the stored row is read
    fresh and the save is refused when it was changed since (revision or ``updated_at``). An
    unedited strategy is not written (v1 rows stay v1 until the user's first edit). Before the
    first v2 write of a v1 row, a one-time backup of that row is stored. Never touches the global
    working queue.
    """
    store._require_access(session)
    s = upgrade(strategy)
    if s["schema_version"] > SCHEMA_VERSION:
        raise StrategyError("This strategy was saved by a newer version of Baseball Explorer; reload the page.")
    backend = store._backend(ITEM_TYPE)
    stored = _fetch(backend, s["id"])
    if base_revision is None:
        if stored is not None:
            raise StrategyError("A strategy with this id already exists; nothing was saved.")
    else:
        if stored is None:
            raise StrategyError("That strategy no longer exists.")
        stored_version = store._schema_version(stored)
        if stored_version > SCHEMA_VERSION:
            raise StrategyError("This strategy was saved by a newer version of Baseball Explorer; reload the page.")
        stored_rev = upgrade(stored)["revision"] if stored_version >= SCHEMA_VERSION else 0
        if stored_rev != int(base_revision) or str(stored.get("updated_at") or "") != s["updated_at"]:
            raise StrategyError("This strategy was changed somewhere else (another tab or device) since you "
                                "opened it. Reload it and make your change again; nothing was saved.")
        if s["revision"] < stored_rev:
            raise StrategyError("This strategy is older than the saved one; reload it. Nothing was saved.")
        if s["revision"] == stored_rev:
            return upgrade(stored)  # nothing edited: nothing to write
    s["name"] = store._clean_name(s["name"], store.list_strategies(session), exclude_id=s["id"])
    now = store._now()
    s["updated_at"] = now
    if stored is not None and store._schema_version(stored) < SCHEMA_VERSION and not s["provenance"].get("migrated_at"):
        s["provenance"]["migrated_at"] = now
    check_size(s, before=stored)
    if stored is not None and store._schema_version(stored) < SCHEMA_VERSION:
        backups = store._backend(BACKUP_ITEM_TYPE)
        if _fetch(backups, s["id"]) is None:
            store._store_call(backups.put, s["id"], str(stored.get("name") or s["name"]),
                              {"backup_of": s["id"], "backed_up_at": now, "strategy": copy.deepcopy(stored)})
    store._store_call(backend.put, s["id"], s["name"], s)
    try:  # Command Center: a created or meaningfully changed strategy updates its one card (best effort)
        from baseball_strategy_activity import report_strategy_saved

        report_strategy_saved(session, stored, s)
    except Exception:
        pass
    return s


# --- research log (API only) --------------------------------------------------------------------


def research_log(session: dict[str, Any], strategy_id: str) -> list[dict[str, Any]]:
    """A strategy's research entries, oldest first (item type ``draft_strategy_research``)."""
    store._require_access(session)
    row = _fetch(store._backend(RESEARCH_ITEM_TYPE), strategy_id) or {}
    return [e for e in row.get("entries") or [] if isinstance(e, dict)]


def append_research(session: dict[str, Any], strategy_id: str, text: str, *, kind: str = "note",
                    player: str = "", source: str = "user", at: str | None = None) -> dict[str, Any]:
    """Append one entry to the strategy's research log (keeps the newest ``RESEARCH_MAX``)."""
    store._require_access(session)
    body = str(text or "").strip()
    if not body:
        raise StrategyError("Write something to add to the research log.")
    if len(body) > RESEARCH_TEXT_MAX:
        raise StrategyError(f"Research entries can be up to {RESEARCH_TEXT_MAX} characters.")
    if source not in NOTE_SOURCES:
        raise StrategyError("Unknown research source.")
    strategy = store.get_strategy(session, strategy_id)
    backend = store._backend(RESEARCH_ITEM_TYPE)
    row = _fetch(backend, strategy_id) or {}
    entry = {"at": at or store._now(), "kind": _text(kind, _SOURCE_MAX) or "note", "text": body,
             "player_key": player_key(player), "source": source}
    entries = ([e for e in row.get("entries") or [] if isinstance(e, dict)] + [entry])[-RESEARCH_MAX:]
    payload = {"schema_version": 1, "strategy_id": strategy_id, "entries": entries, "updated_at": entry["at"]}
    check_size(payload, "This research log")
    store._store_call(backend.put, strategy_id, str(strategy.get("name") or strategy_id), payload)
    return entry


# --- recoverable deletion and restore -------------------------------------------------------------
#
# A deleted strategy moves to its own item type (``draft_strategy_trash``, one row per deletion,
# key ``<strategy id>~<deleted_at>``) and its row is removed from ``draft_strategy``. Releases that
# predate trash only read ``draft_strategy``, so a deleted strategy never reappears there, and
# nothing is lost: Restore moves it back. Trash rows older than RECOVERY_DAYS are purged when the
# owner lists their own Recently deleted strategies (lazily; there is no background job). A
# permanent delete, and the purge, also remove the strategy's research and v1-backup rows unless
# the strategy (or another deleted copy of it) still exists.
#
# Storage lifecycle (cloud): Delete (soft) only *hides* the live row (valid = false), which is fine
# because the trash row holds the recoverable copy. Restore removes the trash row for good (the
# strategy is live again). Delete permanently and the 30-day purge
# *remove* rows for good (`_purge`, a real DELETE scoped to the account): the trash row, the
# strategy's hidden live row (only if it is hidden, never a live strategy), and its research and
# v1-backup rows when nothing else still needs them.


def _parse_ts(value: Any):
    from datetime import datetime, timezone

    try:
        dt = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _delete(backend: Any, key: str) -> None:
    store._store_call(backend.delete, key)


def _purge(backend: Any, key: str, *, only_hidden: bool = False) -> None:
    """Remove a row for good (permanent deletion). Backends without ``purge`` (test fakes whose
    ``delete`` already removes) fall back to ``delete``; ``only_hidden`` never touches a live row."""
    purge = getattr(backend, "purge", None)
    if purge is None:
        if not only_hidden:
            _delete(backend, key)
        return
    store._store_call(lambda k: purge(k, only_hidden=only_hidden), key)


def _purge_strategy_rows(session: dict[str, Any], strategy_id: str, *, trash_id: str) -> None:
    """Everything Delete permanently removes for one trash row: the trash row itself, then, if no
    live strategy and no other deleted copy still uses this id, the hidden live row and the
    research and v1-backup rows."""
    _purge(store._backend(TRASH_ITEM_TYPE), trash_id)
    if not strategy_id or _fetch(store._backend(ITEM_TYPE), strategy_id) is not None:
        return  # the strategy is live again (e.g. the copy kept before Restore Original): keep its rows
    if any(r.get("strategy_id") == strategy_id and r.get("trash_id") != trash_id for r in _trash_rows(session)):
        return  # another deleted copy still needs its research and backup
    _purge(store._backend(ITEM_TYPE), strategy_id, only_hidden=True)
    for item_type in (RESEARCH_ITEM_TYPE, BACKUP_ITEM_TYPE):
        _purge(store._backend(item_type), strategy_id)


def _to_trash(stored: dict[str, Any], *, reason: str, at: str) -> dict[str, Any]:
    sid = str(stored.get("id") or "")
    row = {"schema_version": 1, "trash_id": f"{sid}~{at}", "strategy_id": sid,
           "name": str(stored.get("name") or ""), "deleted_at": at, "reason": reason,
           "strategy": copy.deepcopy(stored)}
    store._store_call(store._backend(TRASH_ITEM_TYPE).put, row["trash_id"], row["name"] or sid, row)
    return row


def _check_base(stored: dict[str, Any], base_revision: int | None, base_updated_at: str | None) -> None:
    """Refuse when the stored row changed since the caller's copy (when the caller passed one)."""
    if base_revision is None and base_updated_at is None:
        return
    stored_rev = upgrade(stored)["revision"] if store._schema_version(stored) >= SCHEMA_VERSION else 0
    if (base_revision is not None and stored_rev != int(base_revision)) or (
            base_updated_at is not None and str(stored.get("updated_at") or "") != str(base_updated_at)):
        raise StrategyError("This strategy was changed somewhere else (another tab or device) since you "
                            "opened it. Reload it first; nothing was changed.")


def soft_delete(session: dict[str, Any], strategy_id: str, *, confirmed: bool,
                base_revision: int | None = None, base_updated_at: str | None = None) -> dict[str, Any]:
    """Move a strategy to Recently deleted (recoverable for RECOVERY_DAYS). Returns the trash row."""
    from strategy_deletion_guard import PAUSED_MESSAGE, deletion_allowed

    if not deletion_allowed():  # checked before anything is written (no half-moved strategy)
        raise StrategyError(PAUSED_MESSAGE)
    if not confirmed:
        raise StrategyError("Confirm before deleting this strategy.")
    store._require_access(session)
    backend = store._backend(ITEM_TYPE)
    stored = _fetch(backend, strategy_id)
    if stored is None:
        raise StrategyError("That strategy no longer exists.")
    _check_base(stored, base_revision, base_updated_at)
    row = _to_trash(stored, reason="deleted", at=store._now())  # the copy first: a failed delete loses nothing
    _delete(backend, strategy_id)
    try:  # Command Center: the resume link goes with the strategy, whichever screen deleted it
        from baseball_strategy_activity import report_strategy_deleted

        report_strategy_deleted(session, stored)
    except Exception:
        pass
    return row


def _trash_rows(session: dict[str, Any]) -> list[dict[str, Any]]:
    store._require_access(session)
    rows = store._store_call(store._backend(TRASH_ITEM_TYPE).all)
    return [r for r in rows or [] if isinstance(r, dict) and r.get("trash_id") and isinstance(r.get("strategy"), dict)]


def list_trash(session: dict[str, Any], *, now: str | None = None) -> list[dict[str, Any]]:
    """Recently deleted strategies, newest first, each with ``days_left``. Purges expired rows."""
    from datetime import timedelta

    current = _parse_ts(now or store._now())
    keep = []
    for row in _trash_rows(session):
        deleted = _parse_ts(row.get("deleted_at"))
        expires = (deleted + timedelta(days=RECOVERY_DAYS)) if deleted else None
        if expires is not None and current is not None and current >= expires:
            _purge_strategy_rows(session, str(row.get("strategy_id") or ""), trash_id=row["trash_id"])
            continue
        if expires is not None and current is not None:
            remaining = expires - current
            left = remaining.days + (1 if remaining.seconds else 0)
        else:
            left = RECOVERY_DAYS
        keep.append({**row, "days_left": max(0, left)})
    return sorted(keep, key=lambda r: str(r.get("deleted_at") or ""), reverse=True)


def _trash_row(session: dict[str, Any], trash_id: str) -> dict[str, Any]:
    row = _fetch(store._backend(TRASH_ITEM_TYPE), trash_id)
    if not isinstance(row, dict) or not isinstance(row.get("strategy"), dict):
        raise StrategyError("That deleted strategy is no longer available.")
    return row


def restore_from_trash(session: dict[str, Any], trash_id: str) -> dict[str, Any]:
    """Put a deleted strategy back. If its id or name is taken again, it comes back as a copy."""
    import uuid

    store._require_access(session)
    row = _trash_row(session, trash_id)
    saved = copy.deepcopy(row["strategy"])
    backend = store._backend(ITEM_TYPE)
    if _fetch(backend, str(saved.get("id"))) is not None:  # e.g. the version kept before Restore Original
        saved["id"] = uuid.uuid4().hex[:12]
        prov = saved.get("provenance") if isinstance(saved.get("provenance"), dict) else {}
        saved["provenance"] = {**prov, "created_from": f"restored_copy:{row.get('strategy_id')}"}
    names = {str(s.get("name") or "").lower() for s in store.list_strategies(session)}
    base = str(saved.get("name") or "Strategy")
    name, n = base, 1
    while name.lower() in names:
        n += 1
        name = f"{base} (restored)" if n == 2 else f"{base} (restored {n - 1})"
    saved["name"] = name[:store.NAME_MAX]
    store._store_call(backend.put, str(saved["id"]), saved["name"], saved)  # back first, then out of the trash
    _purge(store._backend(TRASH_ITEM_TYPE), trash_id)  # the strategy is back: its trash copy goes for good
    return saved


def permanent_delete(session: dict[str, Any], trash_id: str, *, confirmed: bool) -> None:
    """Delete a Recently deleted strategy for good (separately confirmed). Its research and v1
    backup go too, unless the strategy itself, or another deleted copy of it, still exists."""
    from strategy_deletion_guard import PAUSED_MESSAGE, deletion_allowed

    if not deletion_allowed():  # checked before anything is written (no half-moved strategy)
        raise StrategyError(PAUSED_MESSAGE)
    if not confirmed:
        raise StrategyError("Confirm before deleting this strategy permanently.")
    store._require_access(session)
    row = _trash_row(session, trash_id)
    _purge_strategy_rows(session, str(row.get("strategy_id") or ""), trash_id=trash_id)


def restore_original_version(session: dict[str, Any], strategy_id: str, *, confirmed: bool,
                             base_revision: int | None = None, base_updated_at: str | None = None) -> dict[str, Any]:
    """Bring back the strategy as it was before its first v2 save (the v1 backup).

    The current version is kept under Recently deleted first (reason ``before_restore_original``),
    so newer work is never lost, and the usual revision/updated_at check still applies."""
    if not confirmed:
        raise StrategyError("Confirm before restoring the original version.")
    store._require_access(session)
    backup = get_v1_backup(session, strategy_id)
    if not isinstance(backup, dict) or not isinstance(backup.get("strategy"), dict):
        raise StrategyError("There is no original version saved for this strategy.")
    stored = _fetch(store._backend(ITEM_TYPE), strategy_id)
    if stored is None:
        raise StrategyError("That strategy no longer exists.")
    _check_base(stored, base_revision, base_updated_at)
    current = upgrade(stored)
    original = upgrade({**copy.deepcopy(backup["strategy"]), "id": strategy_id})
    now = store._now()
    restored = {**original, "revision": current["revision"] + 1, "updated_at": current["updated_at"],
                "created_at": current["created_at"] or original["created_at"],
                "provenance": {**original["provenance"], "restored_original_at": now},
                "edits": (current["edits"] + [{"rev": current["revision"] + 1, "at": now,
                                               "ops": [{"op": "restore_original"}], "actor": "user"}])[-EDITS_MAX:]}
    _to_trash(stored, reason="before_restore_original", at=now)
    return save_strategy_v2(session, restored, current["revision"])
