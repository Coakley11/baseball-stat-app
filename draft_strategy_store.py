"""Saved Draft Strategies: named, reusable snapshots of the global working queue (Pro).

A strategy is a snapshot, never a second queue: drafting consumes the working queue
(draft_queue_contract) but never a saved strategy. Loading replaces the whole working queue
with the strategy's ordered players (never merges), after confirmation when the queue is not
empty, and leaves the strategy unchanged.

Storage is the account-scoped saved-items table (item_type ``draft_strategy``), so the account
and guest isolation of suite_storage_supabase applies; a single-user install without cloud
storage keeps a JSON file in its workspace. Signed-out guests cannot save. Every operation checks
the ``draft_strategy_library`` capability (FeatureId.DRAFT_STRATEGIES), which becomes Pro-only
when that feature is enforced.

Rows are v1 (written here) or v2 (draft_strategy_v2: the strategy's own editable queue, with the
v1 ``players`` kept as a mirror). Reading works for both; update, rename and duplicate of a v2
row go through draft_strategy_v2 so its queue, revision and edit history stay consistent.
"""

from __future__ import annotations

import copy
import json
import uuid
from datetime import datetime, timezone
from typing import Any

ITEM_TYPE = "draft_strategy"
APP_ID = "baseball"
CAPABILITY = "draft_strategy_library"
SCHEMA_VERSION = 1
NAME_MAX = 80
APPROACHES = ("balanced", "best_available", "value_based", "positional_scarcity", "roster_aware")
_CONTEXT_KEYS = ("room_format", "room_window", "fantasy_draft_projection_style", "room_team_count", "room_rounds")


class StrategyError(RuntimeError):
    """A strategy operation was refused or failed; ``str(exc)`` is safe to show the user."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# --- storage -----------------------------------------------------------------------------


class _CloudBackend:
    """Account-scoped ``suite_saved_items`` rows of one item type."""

    def __init__(self, item_type: str = ITEM_TYPE) -> None:
        self.item_type = item_type

    def put(self, key: str, title: str, payload: dict[str, Any]) -> None:
        import suite_storage_supabase as sss

        sss.upsert_saved_item(APP_ID, self.item_type, key, title=title, payload=payload)

    def all(self) -> list[dict[str, Any]]:
        import suite_storage_supabase as sss

        rows = sss.load_saved_items(app=APP_ID, item_type=self.item_type, limit=200)
        return [r["payload"] for r in rows or [] if isinstance(r, dict) and isinstance(r.get("payload"), dict)]

    def fetch(self, key: str) -> dict[str, Any] | None:
        """One row read fresh from the database (never the per-session read cache)."""
        import suite_storage_supabase as sss

        rows = sss.load_saved_items(app=APP_ID, item_type=self.item_type, item_key=key, limit=1, use_cache=False)
        for r in rows or []:
            if isinstance(r, dict) and isinstance(r.get("payload"), dict):
                return r["payload"]
        return None

    def delete(self, key: str) -> None:
        from strategy_deletion_guard import assert_strategy_deletion_allowed

        assert_strategy_deletion_allowed(ITEM_TYPE)
        import suite_storage_supabase as sss

        sss.invalidate_saved_item(APP_ID, self.item_type, key)

    def purge(self, key: str, *, only_hidden: bool = False) -> int:
        """Remove the row from the database for good (``delete`` only hides it). ``only_hidden``
        removes it only if it is already hidden, never a live row. Used by permanent deletion."""
        from strategy_deletion_guard import assert_strategy_deletion_allowed

        assert_strategy_deletion_allowed(ITEM_TYPE)
        import suite_storage_supabase as sss

        return sss.delete_saved_item(APP_ID, self.item_type, key, only_hidden=only_hidden)


class _LocalBackend:
    """Single-user install without cloud storage: one JSON file per item type in the active workspace
    (``draft_strategies.json`` for strategies, ``<item_type>.json`` beside it for the others)."""

    def __init__(self, item_type: str = ITEM_TYPE) -> None:
        self.item_type = item_type

    def _path(self):
        from suite_workspace import resolve_workspace_id, workspace_dir

        return workspace_dir(resolve_workspace_id()) / "draft_strategies.json"

    def _file(self):
        path = self._path()
        return path if self.item_type == ITEM_TYPE else path.with_name(f"{self.item_type}.json")

    def _read(self) -> dict[str, Any]:
        path = self._file()
        if not path.is_file():
            return {}
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}

    def _write(self, data: dict[str, Any]) -> None:
        path = self._file()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
        tmp.replace(path)

    def put(self, key: str, title: str, payload: dict[str, Any]) -> None:
        del title
        data = self._read()
        data[key] = payload
        self._write(data)

    def all(self) -> list[dict[str, Any]]:
        return [v for v in self._read().values() if isinstance(v, dict)]

    def fetch(self, key: str) -> dict[str, Any] | None:
        row = self._read().get(key)
        return row if isinstance(row, dict) else None

    def delete(self, key: str) -> None:
        from strategy_deletion_guard import assert_strategy_deletion_allowed

        assert_strategy_deletion_allowed(ITEM_TYPE)
        data = self._read()
        data.pop(key, None)
        self._write(data)

    def purge(self, key: str, *, only_hidden: bool = False) -> int:
        """The local file keeps no hidden rows: ``delete`` already removed it, so there is nothing
        hidden to remove; a full purge is the same as ``delete``."""
        if only_hidden:
            return 0
        present = key in self._read()
        self.delete(key)
        return int(present)


def _backend(item_type: str = ITEM_TYPE):
    try:
        from suite_storage_config import cloud_storage_enabled

        if cloud_storage_enabled():
            return _CloudBackend(item_type)
    except ImportError:
        pass
    return _LocalBackend(item_type)


def _require_access(session: dict[str, Any]) -> None:
    try:
        from suite_auth import is_anonymous_guest

        if is_anonymous_guest(session):
            raise StrategyError("Sign in to save and load draft strategies.")
    except ImportError:
        pass
    import baseball_monetization as bm
    from baseball_monetization_ui import snapshot_for_run

    try:
        bm.require(snapshot_for_run(session), CAPABILITY)
    except bm.ProFeatureRequired as exc:
        if exc.loading:  # never decide on a membership that is still loading
            raise StrategyError("Checking your membership… try again in a moment.") from exc
        raise StrategyError("Saved Draft Strategies are a Pro feature.") from exc


def _store_call(fn, *args) -> Any:
    try:
        return fn(*args)
    except StrategyError:
        raise
    except Exception as exc:
        raise StrategyError(f"Couldn't reach saved strategies ({type(exc).__name__}); nothing was changed.") from exc


# --- model -------------------------------------------------------------------------------


def _queue(session: dict[str, Any]) -> list[str]:
    from draft_state import DRAFT_QUEUE_KEY, _normalize_player_list

    return _normalize_player_list(session.get(DRAFT_QUEUE_KEY))


def _entries_from_queue(session: dict[str, Any], notes: dict[str, str] | None) -> list[dict[str, Any]]:
    meta = session.get("_queue_player_meta") if isinstance(session.get("_queue_player_meta"), dict) else {}
    notes = {str(k).lower(): str(v) for k, v in (notes or {}).items()}
    out = []
    for rank, name in enumerate(_queue(session), start=1):
        m = meta.get(name.lower()) if isinstance(meta.get(name.lower()), dict) else {}
        out.append({"rank": rank, "name": name, "player_id": str(m.get("player_id") or ""),
                    "position": str(m.get("position") or ""), "note": notes.get(name.lower(), "")})
    return out


def current_draft_context(session: dict[str, Any]) -> dict[str, Any]:
    """The draft settings a strategy was prepared under (copied, small)."""
    ctx = {k: copy.deepcopy(session.get(k)) for k in _CONTEXT_KEYS if session.get(k) not in (None, "")}
    shared = session.get("draft_shared_settings")
    if isinstance(shared, dict):
        ctx["shared_settings"] = {k: v for k, v in shared.items() if isinstance(v, (str, int, float, bool))}
    # Which league / temporary setup the settings came from (2026-12-08), so a saved strategy keeps its own
    # history and isn't rewritten when the Active League changes.
    try:
        from fantasy_settings_context import effective_fantasy_settings

        eff = effective_fantasy_settings(session)
        ctx["effective_settings"] = {"source": eff.source, "league": eff.league_name, "window": eff.projection_window,
                                     "format": eff.scoring_format, "style": eff.projection_style}
    except Exception:
        pass
    return ctx


def _clean_name(name: str, existing: list[dict[str, Any]], *, exclude_id: str = "") -> str:
    clean = " ".join(str(name or "").split())[:NAME_MAX]
    if not clean:
        raise StrategyError("Give the strategy a name.")
    if any(s.get("name", "").lower() == clean.lower() and s.get("id") != exclude_id for s in existing):
        raise StrategyError(f"You already have a strategy named “{clean}”.")
    return clean


def _schema_version(row: dict[str, Any]) -> int:
    try:
        return int(row.get("schema_version") or 0)
    except (TypeError, ValueError):
        return 0


def list_strategies(session: dict[str, Any]) -> list[dict[str, Any]]:
    """Saved strategies, most recently updated first.

    Any ``schema_version >= 1`` is listed: later versions keep the v1 fields (``players`` in
    rank order, ``name``, ``approach``, ``context``), so this release still reads rows a newer
    release upgraded, and a rollback never hides a strategy.
    """
    _require_access(session)
    rows = [s for s in _store_call(_backend().all) if _schema_version(s) >= 1 and s.get("id")]
    return sorted(rows, key=lambda s: str(s.get("updated_at") or ""), reverse=True)


def get_strategy(session: dict[str, Any], strategy_id: str) -> dict[str, Any]:
    for s in list_strategies(session):
        if s.get("id") == strategy_id:
            return s
    raise StrategyError("That strategy no longer exists.")


def _put(strategy: dict[str, Any]) -> dict[str, Any]:
    before = None
    try:  # Command Center only: what was stored before (best effort, one read)
        fetch = getattr(_backend(), "fetch", None)
        before = _store_call(fetch, strategy["id"]) if callable(fetch) else None
    except Exception:
        before = None
    _store_call(_backend().put, strategy["id"], strategy["name"], strategy)
    try:
        from baseball_strategy_activity import report_strategy_saved

        report_strategy_saved(None, before if isinstance(before, dict) else None, strategy)
    except Exception:
        pass
    return strategy


def save_strategy(
    session: dict[str, Any],
    name: str,
    *,
    approach: str = "balanced",
    notes: dict[str, str] | None = None,
    explanations: list[str] | None = None,
) -> dict[str, Any]:
    """Save the current working queue as a new named strategy."""
    _require_access(session)
    entries = _entries_from_queue(session, notes)
    if not entries:
        raise StrategyError("Add players to your queue before saving a strategy.")
    now = _now()
    strategy = {
        "schema_version": SCHEMA_VERSION,
        "id": uuid.uuid4().hex[:12],
        "name": _clean_name(name, list_strategies(session)),
        "approach": approach if approach in APPROACHES else "balanced",
        "players": entries,
        "explanations": [str(x) for x in (explanations or [])][:20],
        "context": current_draft_context(session),
        "created_at": now,
        "updated_at": now,
    }
    return _put(strategy)


def update_strategy(session: dict[str, Any], strategy_id: str, *, confirm_overwrite: bool,
                    notes: dict[str, str] | None = None) -> dict[str, Any]:
    """Overwrite a strategy's players with the current working queue (explicit, confirmed).

    The strategy's own notes are kept; ``notes`` (the user's current queue notes) are laid over them.
    """
    if not confirm_overwrite:
        raise StrategyError("Confirm before replacing this strategy's players with your current queue.")
    current = get_strategy(session, strategy_id)
    merged = {p["name"]: p.get("note", "") for p in current.get("players") or [] if p.get("name")}
    merged = {str(k).lower(): v for k, v in merged.items()}
    merged.update({str(k).lower(): v for k, v in (notes or {}).items() if str(v or "").strip()})
    entries = _entries_from_queue(session, merged)
    if not entries:
        raise StrategyError("Your queue is empty; the strategy was not changed.")
    if _schema_version(current) >= 2:  # keep a v2 strategy's own queue, revision and history
        import draft_strategy_v2 as v2

        s = v2.upgrade(current)
        base = s["revision"]
        meta = session.get("_queue_player_meta") if isinstance(session.get("_queue_player_meta"), dict) else {}
        s = v2.replace_queue(s, [{**e, "team": str((meta.get(e["name"].lower()) or {}).get("team") or "")}
                                 for e in entries], context=current_draft_context(session))
        for e in entries:
            if e["note"].strip():
                s = v2.set_note(s, e["name"], e["note"][:v2.NOTE_MAX])
        return v2.save_strategy_v2(session, s, base)
    updated = {**copy.deepcopy(current), "players": entries, "context": current_draft_context(session), "updated_at": _now()}
    return _put(updated)


def rename_strategy(session: dict[str, Any], strategy_id: str, new_name: str) -> dict[str, Any]:
    current = get_strategy(session, strategy_id)
    name = _clean_name(new_name, list_strategies(session), exclude_id=strategy_id)
    if _schema_version(current) >= 2:
        import draft_strategy_v2 as v2

        s = v2.upgrade(current)
        return v2.save_strategy_v2(session, v2.rename(s, name), s["revision"])
    return _put({**copy.deepcopy(current), "name": name, "updated_at": _now()})


def duplicate_strategy(session: dict[str, Any], strategy_id: str, new_name: str = "") -> dict[str, Any]:
    current = get_strategy(session, strategy_id)
    existing = list_strategies(session)
    name = _clean_name(new_name or f"{current['name']} (copy)", existing)
    now = _now()
    if _schema_version(current) >= 2:  # a fresh history for the copy
        import draft_strategy_v2 as v2

        s = v2.upgrade(current)
        s.update({"id": uuid.uuid4().hex[:12], "name": name, "created_at": now, "updated_at": now, "revision": 0,
                  "edits": [], "provenance": {"migrated_from": None, "migrated_at": None,
                                              "created_from": f"duplicate:{current['id']}"}})
        return v2.save_strategy_v2(session, s, None)
    return _put({**copy.deepcopy(current), "id": uuid.uuid4().hex[:12], "name": name, "created_at": now, "updated_at": now})


def delete_strategy(session: dict[str, Any], strategy_id: str, *, confirmed: bool) -> None:
    """Move the strategy to Recently deleted (recoverable for 30 days; draft_strategy_v2.soft_delete)."""
    from strategy_deletion_guard import PAUSED_MESSAGE, deletion_allowed

    if not deletion_allowed():  # the Slice 0 pause doubles as a switch
        raise StrategyError(PAUSED_MESSAGE)
    if not confirmed:
        raise StrategyError("Confirm before deleting this strategy.")
    doomed = get_strategy(session, strategy_id)
    import draft_strategy_v2 as v2

    v2.soft_delete(session, strategy_id, confirmed=True)
    try:  # Command Center: the strategy's resume link goes away with it
        from baseball_strategy_activity import report_strategy_deleted

        report_strategy_deleted(session, doomed)
    except Exception:
        pass
    forget_loaded(session, strategy_id)
    import draft_strategy_work as work

    work.deselect(session, strategy_id)


LOADED_KEY = "_draft_strategy_loaded"


def loaded_record(strategy: dict[str, Any], queue: list[str]) -> dict[str, Any]:
    """What the working queue was built from (session ``_draft_strategy_loaded``).

    ``notes``/``approach`` feed Adaptive Queue explanations (draft_queue_modes); ``queue`` is the
    working queue right after loading, so the page can tell whether it was edited since.
    """
    return {
        "id": strategy.get("id"), "name": strategy.get("name"), "approach": strategy.get("approach"),
        "notes": {str(p.get("name") or ""): str(p.get("note") or "") for p in strategy.get("players") or []
                  if str(p.get("note") or "").strip()},
        "queue": list(queue),
    }


def forget_loaded(session: dict[str, Any], strategy_id: str | None = None) -> bool:
    """Drop the "loaded from" record (all of it, or only when it names ``strategy_id``) and mark
    the workspace for the end-of-run save. Returns True when something was dropped.

    The record is a session copy of where the Global Queue came from. Dropping it never touches the
    Global Queue's players, order or its own notes, or any stored strategy, trash row or research.
    """
    loaded = session.get(LOADED_KEY)
    if loaded is None:
        return False
    if strategy_id is not None and isinstance(loaded, dict) and str(loaded.get("id") or "") != str(strategy_id):
        return False
    session.pop(LOADED_KEY, None)
    try:
        from draft_queue_modes import mark_personal_change

        mark_personal_change(session)
    except ImportError:
        pass
    return True


def active_loaded_record(session: dict[str, Any], *, strategies: list[dict[str, Any]] | None = None
                         ) -> dict[str, Any] | None:
    """The "loaded from" record only while its strategy is a live (not deleted) strategy of this account.

    * The strategy is confirmed gone (deleted here or on another device, purged): the record is
      dropped (``forget_loaded``), so it stops feeding the caption, Adaptive notes and new strategies.
      The deleted strategy keeps its own notes, pins and research in Recently deleted.
    * Access refused (signed out, not entitled) or storage unreachable: None for this run, and the
      record is kept, because a transient failure must never erase anything.
    """
    loaded = session.get(LOADED_KEY)
    if not isinstance(loaded, dict) or not loaded.get("id"):
        if loaded is not None:
            forget_loaded(session)  # malformed: it can't name a strategy
        return None
    if strategies is None:
        try:
            _require_access(session)
        except StrategyError:
            return None
        try:
            strategies = list_strategies(session)
        except StrategyError:
            return None
    live = {str(s.get("id")) for s in strategies if isinstance(s, dict) and s.get("id")}
    if str(loaded["id"]) in live:
        return loaded
    forget_loaded(session)
    return None


def reconcile_loaded_strategy(session: dict[str, Any], *, strategies: list[dict[str, Any]] | None = None) -> None:
    """Call before anything reads the "loaded from" record in a run (the page, the Adaptive panel,
    new strategies from the Global Queue, AMI). Never raises."""
    try:
        active_loaded_record(session, strategies=strategies)
    except Exception:
        pass


def load_strategy(session: dict[str, Any], strategy_id: str, *, confirm_replace: bool = False) -> dict[str, Any]:
    """Replace the whole working queue with the strategy's ordered players.

    Returns ``{"needs_confirmation": True, ...}`` (and changes nothing) when the queue is not empty
    and ``confirm_replace`` is False. The strategy itself is never modified.
    """
    strategy = get_strategy(session, strategy_id)
    names = [str(p.get("name") or "").strip() for p in sorted(strategy.get("players") or [], key=lambda p: int(p.get("rank") or 0))]
    names = [n for n in names if n]
    current = _queue(session)
    if current and not confirm_replace:
        return {
            "needs_confirmation": True,
            "message": (
                f"Loading this strategy will replace your current {len(current)}-player queue with the "
                f"{len(names)} players in {strategy['name']}. Continue?"
            ),
        }
    from draft_state import sync_draft_queue

    meta = session.get("_queue_player_meta") if isinstance(session.get("_queue_player_meta"), dict) else {}
    meta = dict(meta)
    for p in strategy.get("players") or []:
        key = str(p.get("name") or "").strip().lower()
        if key and p.get("player_id"):
            meta[key] = {**(meta.get(key) or {}), "player_id": p["player_id"],
                         "position": (meta.get(key) or {}).get("position") or p.get("position") or "—",
                         "team": (meta.get(key) or {}).get("team") or "—"}
    sync_draft_queue(session, names, reason="load_saved_strategy")
    session["_queue_player_meta"] = meta
    session[LOADED_KEY] = loaded_record(strategy, _queue(session))
    return {"needs_confirmation": False, "loaded": len(names), "warnings": _context_warnings(strategy, session)}


def _context_warnings(strategy: dict[str, Any], session: dict[str, Any]) -> list[str]:
    saved, now = strategy.get("context") or {}, current_draft_context(session)
    labels = {"room_format": "scoring format", "room_team_count": "number of teams", "room_rounds": "rounds",
              "room_window": "projection window", "fantasy_draft_projection_style": "projection style"}
    out = []
    for key, label in labels.items():
        if key in saved and key in now and saved[key] != now[key]:
            out.append(f"This strategy was prepared for {label} {saved[key]}; your current draft uses {now[key]}.")
    return out
