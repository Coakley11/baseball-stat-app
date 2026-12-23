"""Official league settings: what a league's commissioner can review and change after the league is saved.

Owner assignment 2026-12-08 ("Complete canonical fantasy settings"): saved leagues keep their real scoring
configuration — Roto categories, Points values, projection window and approach, roster/lineup — and the commissioner
can change supported settings with authorization, confirmation and a history. Personal research preferences (a
page's own window, a temporary Simulator override, a strategy's settings) are separate and never changed here.

Where the settings live (one place, reused everywhere):
* the league context (``fantasy_league_context``): ``fantasy_format`` and ``scoring_settings`` {``hitter_categories``,
  ``points_weights``, ``projection_window``, ``projection_style``} — already read by ``fantasy_settings_context``
  (Draft Strategy, Draft Assistant, Simulator defaults, AMI), weekly scoring and official standings;
* ``official_settings`` {version, the values above, updated_at, updated_by} + ``official_settings_history`` on the
  context, copied into the shared league document so every manager's copy follows the commissioner's
  (``fantasy_shared_league_store``: written by the commissioner's push, pulled by version, never downgraded).

Rules:
* Only the commissioner (the stored commissioner for a shared league) changes official settings; everyone else sees
  them read-only. A private league (no other managers) is its owner's.
* Scoring (format, categories, point values) is locked once any scoring period is final: season standings add up
  every week's totals under one set of categories, so a change would rewrite results already published. Nothing is
  recalculated; history and drafts are never altered.
* A legacy league without saved categories/point values shows the documented default and says it is a default.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any, Mapping, MutableMapping

OFFICIAL_KEY = "official_settings"
HISTORY_KEY = "official_settings_history"
HISTORY_CAP = 100

FORMATS = ("5x5 Roto", "Points League")
ROTO_CATEGORIES = ("R", "HR", "RBI", "SB", "AVG", "OBP", "SLG", "OPS", "H", "2B", "3B", "BB", "TB")
POINT_STATS = ("H", "2B", "3B", "HR", "R", "RBI", "SB", "BB", "HBP", "TB")
STANDARD_5X5 = ("R", "HR", "RBI", "SB", "AVG")
# The app's documented default hitter point values (Lineup Management's Points League defaults).
DEFAULT_POINTS = {"HR": 4.0, "SB": 2.0, "R": 1.0, "RBI": 1.0, "H": 1.0, "BB": 1.0}
WINDOWS = (2, 3, 4, 5)
STYLES = ("Conservative", "Balanced", "Aggressive")
DEFAULT_WINDOW, DEFAULT_STYLE = 3, "Balanced"


def normalize_style(value: Any) -> str:
    """The official wording of a projection approach. The rest of the app stores "Aggressive / Upside" for Aggressive
    (shared_draft_context); both are the same official value (Owner QA 2026-12-23, B2: the league showed "Balanced
    (default — not saved)" for a league saved as Aggressive / Upside)."""
    s = str(value or "").strip()
    if not s or s in STYLES:
        return s
    low = s.lower()
    for style in STYLES:
        if low.startswith(style.lower()):
            return style
    return s

FIELD_LABELS = {
    "fantasy_format": "Scoring format",
    "hitter_categories": "Scoring categories",
    "points_weights": "Point values",
    "projection_window": "Projection window",
    "projection_style": "Projection approach",
}
SCORING_FIELDS = ("fantasy_format", "hitter_categories", "points_weights")


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _norm_format(value: Any) -> str:
    s = str(value or "").strip().lower()
    if not s:
        return ""
    return "Points League" if "point" in s else "5x5 Roto"


def _norm_categories(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for c in value:
        c = str(c or "").strip().upper()
        c = "AVG" if c == "BA" else c
        if c in ROTO_CATEGORIES and c not in out:
            out.append(c)
    return out


def _norm_points(value: Any) -> dict[str, float]:
    out: dict[str, float] = {}
    if isinstance(value, Mapping):
        for k, v in value.items():
            k = str(k or "").strip().upper()
            try:
                f = float(v)
            except (TypeError, ValueError):
                continue
            if k in POINT_STATS and f != 0:
                out[k] = f
    return out


def _int(value: Any) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------------------------------------------ reading
def read_official_settings(context: Mapping[str, Any] | None) -> dict[str, Any]:
    """The league's settings with, for each, whether it is saved for this league or a documented default."""
    ctx = context or {}
    scoring = ctx.get("scoring_settings") if isinstance(ctx.get("scoring_settings"), Mapping) else {}
    fmt = _norm_format(ctx.get("fantasy_format") or scoring.get("scoring_type"))
    cats = _norm_categories(scoring.get("hitter_categories"))
    pts = _norm_points(scoring.get("points_weights"))
    window = _int(scoring.get("projection_window") if scoring.get("projection_window") is not None
                  else scoring.get("lookback_window"))
    style = normalize_style(scoring.get("projection_style"))
    out = {
        "fantasy_format": fmt or "5x5 Roto",
        "hitter_categories": cats or list(STANDARD_5X5),
        "points_weights": pts or dict(DEFAULT_POINTS),
        "projection_window": window if window in WINDOWS else DEFAULT_WINDOW,
        "projection_style": style if style in STYLES else DEFAULT_STYLE,
        "saved": {
            "fantasy_format": bool(fmt),
            "hitter_categories": bool(cats),
            "points_weights": bool(pts),
            "projection_window": window in WINDOWS,
            "projection_style": style in STYLES,
        },
        "lineup": _lineup(ctx),
        "waivers": "Immediate add/drop — waiver schedules aren't supported yet.",
        "version": int((ctx.get(OFFICIAL_KEY) or {}).get("version") or 0),
        "history": list(ctx.get(HISTORY_KEY) or []),
    }
    return out


def _lineup(ctx: Mapping[str, Any]) -> dict[str, Any]:
    roster = ctx.get("roster_settings") if isinstance(ctx.get("roster_settings"), Mapping) else {}
    fmt = roster.get("lineup_format") if isinstance(roster.get("lineup_format"), Mapping) else {}
    slots = list(fmt.get("lineup_slots") or [])
    if not slots and isinstance(roster.get("roster_slots"), Mapping):
        for pos, n in roster["roster_slots"].items():
            n = _int(n) or 0
            if str(pos).upper() not in ("BN", "BENCH", "IL") and n > 0:
                slots.extend([str(pos).upper()] * n)
    return {"lineup_slots": slots, "roster_capacity": _int(fmt.get("roster_capacity")),
            "configured": bool(fmt.get("lineup_slots"))}


def legacy_notes(settings: Mapping[str, Any]) -> list[str]:
    """Plain statements of what this league doesn't have saved (and the default used instead)."""
    saved = settings.get("saved") or {}
    notes = []
    if not saved.get("fantasy_format"):
        notes.append("No scoring format is saved for this league; the app assumes **5x5 Roto**.")
    if settings.get("fantasy_format") == "Points League" and not saved.get("points_weights"):
        notes.append("No point values are saved for this league; the app uses its default hitter values ("
                     + ", ".join(f"{k} {v:g}" for k, v in DEFAULT_POINTS.items()) + ").")
    if settings.get("fantasy_format") != "Points League" and not saved.get("hitter_categories"):
        notes.append("No scoring categories are saved for this league; the app uses standard **5x5** (R, HR, RBI, "
                     "SB, AVG).")
    if not saved.get("projection_window"):
        notes.append(f"No projection window is saved; the app uses **{DEFAULT_WINDOW} seasons**.")
    return notes


def scoring_lock(context: Mapping[str, Any] | None) -> str:
    """Why scoring can't change now ('' when it can): any finalized scoring period."""
    try:
        from fantasy_season_ledger import list_periods

        final = [p for p in list_periods(dict(context or {})) if str(p.get("finalized_at") or "").strip()]
    except Exception:
        final = []
    if final:
        last = final[-1]
        return (f"Scoring is locked: {len(final)} scoring period{'s' if len(final) != 1 else ''} (through "
                f"{last.get('label') or 'Week ' + str(last.get('number'))}) are already final, and season standings "
                "add every week up under one set of categories. Changing them now would rewrite published results.")
    return ""


# ------------------------------------------------------------------------------------------------- authorization
def _user_id(session: Mapping[str, Any]) -> str:
    return str(session.get("_suite_auth_user_id") or "").strip()


def can_edit(session: Mapping[str, Any], context: Mapping[str, Any] | None) -> tuple[bool, str]:
    """(allowed, reason). A shared league: its stored commissioner only (decided from the stored league, never this
    account's local copy). A private league: its owner. Unverifiable → refused."""
    refuse = "Only the league's commissioner can change official league settings."
    if not isinstance(context, Mapping):
        return False, "No league selected."
    try:
        from fantasy_league_identity import resolve_canonical_league_id
        from fantasy_shared_league_authz import is_league_commissioner as stored_is_commissioner
        from fantasy_shared_league_store import get_shared_league_store

        lid = resolve_canonical_league_id(dict(context))
        doc = get_shared_league_store().load(lid) if lid else None
    except Exception:
        return False, "The league couldn't be checked just now, so its settings can't be changed. Try again."
    if isinstance(doc, dict) and doc:
        return (True, "") if stored_is_commissioner(session, doc) else (False, refuse)  # type: ignore[arg-type]
    meta = context.get("metadata") or {}
    owner = str(meta.get("commissioner_user_id") or "").strip()
    uid = _user_id(session)
    if owner and uid and owner != uid:
        try:
            from fantasy_league_team_ownership import account_user_ids_match

            if not account_user_ids_match(owner, uid):
                return False, refuse
        except ImportError:
            return False, refuse
    if meta.get("joined_via_invite") and not owner:
        return False, refuse
    return True, ""


# -------------------------------------------------------------------------------------------------- changing
def normalize_changes(changes: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if "fantasy_format" in changes:
        out["fantasy_format"] = _norm_format(changes["fantasy_format"]) or "5x5 Roto"
    if "hitter_categories" in changes:
        out["hitter_categories"] = _norm_categories(changes["hitter_categories"])
    if "points_weights" in changes:
        out["points_weights"] = _norm_points(changes["points_weights"])
    if "projection_window" in changes:
        out["projection_window"] = _int(changes["projection_window"])
    if "projection_style" in changes:
        out["projection_style"] = normalize_style(changes["projection_style"])
    return out


def validate(current: Mapping[str, Any], changes: Mapping[str, Any]) -> list[str]:
    errs = []
    fmt = changes.get("fantasy_format", current.get("fantasy_format"))
    if fmt not in FORMATS:
        errs.append("Choose Roto or Points scoring.")
    if fmt != "Points League" and "hitter_categories" in changes and not (3 <= len(changes["hitter_categories"]) <= 8):
        errs.append("A Roto league needs between 3 and 8 hitting categories.")
    if fmt == "Points League" and "points_weights" in changes and not changes["points_weights"]:
        errs.append("A Points league needs at least one point value.")
    if "projection_window" in changes and changes["projection_window"] not in WINDOWS:
        errs.append("The projection window is 2 to 5 seasons.")
    if "projection_style" in changes and normalize_style(changes["projection_style"]) not in STYLES:
        errs.append("Choose a projection approach: " + ", ".join(STYLES) + ".")
    return errs


def diff(current: Mapping[str, Any], changes: Mapping[str, Any]) -> dict[str, tuple[Any, Any]]:
    """{field: (before, after)} for the values that actually change."""
    out = {}
    for field, after in changes.items():
        before = current.get(field)
        if field == "hitter_categories":
            same = list(before or []) == list(after or [])
        elif field == "points_weights":
            same = {k: float(v) for k, v in (before or {}).items()} == {k: float(v) for k, v in (after or {}).items()}
        else:
            same = before == after
        if not same:
            out[field] = (copy.deepcopy(before), copy.deepcopy(after))
    return out


def describe_value(field: str, value: Any) -> str:
    if field == "hitter_categories":
        return ", ".join(value or []) or "—"
    if field == "points_weights":
        return ", ".join(f"{k} {float(v):g}" for k, v in (value or {}).items()) or "—"
    if field == "projection_window":
        return f"{value} seasons"
    return str(value)


def consequences(context: Mapping[str, Any], changes: Mapping[str, tuple[Any, Any]]) -> list[str]:
    """What the change affects, in plain words, shown before the commissioner confirms."""
    out = []
    if any(f in changes for f in SCORING_FIELDS):
        out.append("**Scoring** — official standings, weekly scoring, the Waiver Wire and every manager's Draft "
                   "Assistant, Draft Strategy and AMI recommendations use the new scoring from now on.")
        out.append("No scoring period is final yet, so no published result changes. Saved drafts and their "
                   "results are not changed.")
    if "projection_window" in changes or "projection_style" in changes:
        out.append("**Projection defaults** — the league's research defaults (Draft Strategy, Draft Assistant, the "
                   "Simulator setup, Trends, Valuation, AMI). Managers' own temporary research choices and saved "
                   "strategies keep their own settings.")
    out.append("Every manager in the league sees the change; it is recorded in the league's settings history.")
    return out


def save_official_settings(session: MutableMapping[str, Any], context_id: str, changes: Mapping[str, Any], *,
                           reason: str = "", actor_name: str = "") -> dict[str, Any]:
    """Apply confirmed changes to one league. Returns {ok, message, changed, version}. Never touches drafts,
    finalized results or strategies."""
    from fantasy_league_context import get_league_context, upsert_league_context

    ctx = get_league_context(session, context_id)  # type: ignore[arg-type]
    if not isinstance(ctx, dict):
        return {"ok": False, "message": "That league isn't in your Saved Draft Library."}
    ctx = freshest(ctx)  # compare the change with the latest official settings, not a stale local copy
    allowed, why = can_edit(session, ctx)
    if not allowed:
        return {"ok": False, "message": why}
    current = read_official_settings(ctx)
    norm = normalize_changes(changes)
    errs = validate(current, norm)
    if errs:
        return {"ok": False, "message": " ".join(errs)}
    changed = diff(current, norm)
    for f, v in norm.items():  # a legacy league's default confirmed as its own setting counts as a change
        if f not in changed and not current["saved"].get(f):
            changed[f] = (None, copy.deepcopy(v))
    # A format switch without values: keep what's shown (the defaults become saved values, said plainly).
    if not changed:
        return {"ok": True, "message": "Nothing changed — those are already the league's settings.", "changed": {},
                "version": current["version"]}
    lock = scoring_lock(ctx)
    if lock and any(f in changed for f in SCORING_FIELDS):
        return {"ok": False, "message": lock + " Projection defaults can still be changed."}

    original = copy.deepcopy(ctx)
    # A shared league: the stored league decides the next version (this copy may be behind), and is updated first-class.
    lid, stored_before = "", None
    try:
        from fantasy_league_identity import resolve_canonical_league_id
        from fantasy_shared_league_store import get_shared_league_store

        lid = resolve_canonical_league_id(ctx) or ""
        stored_before = get_shared_league_store().load(lid) if lid else None
    except Exception:
        return {"ok": False, "message": "The league couldn't be reached just now. Nothing was changed — try again."}
    stored_version = int(((stored_before or {}).get(OFFICIAL_KEY) or {}).get("version") or 0)
    ctx = copy.deepcopy(ctx)
    scoring = dict(ctx.get("scoring_settings") or {})
    after = {**{k: current[k] for k in FIELD_LABELS}, **norm}
    if "fantasy_format" in norm:
        ctx["fantasy_format"] = norm["fantasy_format"]
        scoring["scoring_type"] = "Points" if norm["fantasy_format"] == "Points League" else "Roto (5x5)"
    for f in ("hitter_categories", "points_weights", "projection_window", "projection_style"):
        if f in norm:
            scoring[f] = copy.deepcopy(norm[f])
    ctx["scoring_settings"] = scoring
    version = max(int(current["version"]), stored_version) + 1
    stamp = _now()
    uid = _user_id(session)
    ctx[OFFICIAL_KEY] = {"version": version, "updated_at": stamp, "updated_by_user_id": uid,
                         "updated_by": str(actor_name or "")[:80],
                         **{f: copy.deepcopy(after[f]) for f in FIELD_LABELS}}
    entry = {"version": version, "at": stamp, "by_user_id": uid, "by": str(actor_name or "")[:80],
             "reason": str(reason or "").strip()[:300],
             "changes": {f: {"before": b, "after": a} for f, (b, a) in changed.items()}}
    history = list(ctx.get(HISTORY_KEY) or [])
    history.append(entry)
    ctx[HISTORY_KEY] = history[-HISTORY_CAP:]
    upsert_league_context(session, ctx)  # type: ignore[arg-type]

    shared_note = ""
    if isinstance(stored_before, dict) and stored_before:
        ok_shared = False
        try:
            from fantasy_shared_league_store import get_shared_league_store, push_league_context_to_shared

            saved = push_league_context_to_shared(session, ctx)  # type: ignore[arg-type]
            stored = get_shared_league_store().load(lid) or {}
            ok_shared = bool(saved) and int((stored.get(OFFICIAL_KEY) or {}).get("version") or 0) == version
        except Exception:
            ok_shared = False
        if not ok_shared:
            # Never leave this manager's copy different from the league's: put the original back.
            upsert_league_context(session, original)  # type: ignore[arg-type]
            return {"ok": False, "message": "The shared league couldn't be updated, so nothing was changed — try "
                                             "again.", "changed": {}, "version": current["version"]}
        shared_note = " Every manager in the league now uses these settings."
    session.pop("_shared_ctx_sync_soft", None)  # never merge a pre-save cached copy back over the saved settings
    _refresh_caches(session, ctx)
    try:
        from baseball_persistent_state import force_save_baseball_state

        import streamlit as st

        force_save_baseball_state(st, reason="official_league_settings")
    except Exception:
        pass
    names = ", ".join(FIELD_LABELS[f] for f in changed)
    return {"ok": True, "message": f"Saved: {names} (settings version {version}).{shared_note}", "changed": changed,
            "version": version}


def _refresh_caches(session: MutableMapping[str, Any], ctx: Mapping[str, Any]) -> None:
    """Weekly scoring caches the league's scoring per context; the research pages copy league defaults once per
    league fingerprint (which includes the settings version)."""
    session.pop("_weekly_scoring_profile_cache", None)
    try:
        from fantasy_league_context import get_active_league_context
        from fantasy_settings_context import sync_league_defaults

        active = get_active_league_context(session, respect_source_priority=False)  # type: ignore[arg-type]
        if isinstance(active, Mapping) and str(active.get("league_context_id")) == str(ctx.get("league_context_id")):
            sync_league_defaults(session, force=True, source_page="league_settings")
    except Exception:
        pass


def freshest(context: Mapping[str, Any]) -> dict[str, Any]:
    """The context with the newest official settings: the stored shared league's when they are newer than this
    account's local copy (cloud QA 2026-12-09: right after a save, a local copy rebuilt from a cached document showed
    the previous settings, and the next change reviewed as "Nothing would change")."""
    out = copy.deepcopy(dict(context))
    try:
        from fantasy_league_identity import resolve_canonical_league_id
        from fantasy_shared_league_store import get_shared_league_store

        lid = resolve_canonical_league_id(out)
        doc = get_shared_league_store().load(lid) if lid else None
    except Exception:
        doc = None
    if isinstance(doc, Mapping):
        apply_shared(out, doc)
    return out


# ------------------------------------------------------------------------------------ shared league document sync
def shared_fields(context: Mapping[str, Any]) -> dict[str, Any]:
    """What the shared league document carries (only when the league has official settings)."""
    out = {}
    if isinstance(context.get(OFFICIAL_KEY), Mapping) and context[OFFICIAL_KEY].get("version"):
        out[OFFICIAL_KEY] = copy.deepcopy(dict(context[OFFICIAL_KEY]))
        out[HISTORY_KEY] = copy.deepcopy(list(context.get(HISTORY_KEY) or []))[-HISTORY_CAP:]
    return out


def newer_of(existing: Mapping[str, Any] | None, document: MutableMapping[str, Any]) -> None:
    """On a push: never replace the stored settings with an older version (a manager or device with a stale copy)."""
    if not isinstance(existing, Mapping):
        return
    have = int((existing.get(OFFICIAL_KEY) or {}).get("version") or 0)
    mine = int((document.get(OFFICIAL_KEY) or {}).get("version") or 0)
    if have > mine:
        document[OFFICIAL_KEY] = copy.deepcopy(existing[OFFICIAL_KEY])
        document[HISTORY_KEY] = copy.deepcopy(list(existing.get(HISTORY_KEY) or []))


def apply_shared(out: MutableMapping[str, Any], shared: Mapping[str, Any]) -> None:
    """On a pull: a newer stored version becomes this manager's copy (format, categories, points, window, style)."""
    block = shared.get(OFFICIAL_KEY)
    if not isinstance(block, Mapping):
        return
    have = int((out.get(OFFICIAL_KEY) or {}).get("version") or 0)
    if int(block.get("version") or 0) <= have:
        return
    scoring = dict(out.get("scoring_settings") or {})
    fmt = _norm_format(block.get("fantasy_format"))
    if fmt:
        out["fantasy_format"] = fmt
        scoring["scoring_type"] = "Points" if fmt == "Points League" else "Roto (5x5)"
    for f in ("hitter_categories", "points_weights", "projection_window", "projection_style"):
        if block.get(f) not in (None, "", [], {}):
            scoring[f] = copy.deepcopy(block[f])
    out["scoring_settings"] = scoring
    out[OFFICIAL_KEY] = copy.deepcopy(dict(block))
    out[HISTORY_KEY] = copy.deepcopy(list(shared.get(HISTORY_KEY) or []))
