"""League Settings panel: review a league's official settings; the commissioner changes supported ones after a
review-and-confirm step (owner assignment 2026-12-08). Used by Saved Draft Library (Active League) and, later, the
League Discussion Room. Logic lives in ``league_official_settings``; this module only draws it."""

from __future__ import annotations

import html
import re
import uuid
from typing import Any

import league_official_settings as los

_PENDING = "_lgs_pending_change"
_RESULT = "_lgs_last_result"


def _ctx_label(ctx: dict[str, Any]) -> str:
    return str(ctx.get("display_name") or ctx.get("league_name") or "This league").strip()


def _summary_rows(s: dict[str, Any]) -> list[tuple[str, str, bool]]:
    saved = s["saved"]
    rows = [("Scoring format", s["fantasy_format"], saved["fantasy_format"])]
    if s["fantasy_format"] == "Points League":
        rows.append(("Point values", los.describe_value("points_weights", s["points_weights"]), saved["points_weights"]))
    else:
        rows.append(("Scoring categories", los.describe_value("hitter_categories", s["hitter_categories"]),
                     saved["hitter_categories"]))
    rows += [("Projection window", f"{s['projection_window']} seasons", saved["projection_window"]),
             ("Projection approach", s["projection_style"], saved["projection_style"])]
    lu = s["lineup"]
    rows.append(("Lineup positions", " · ".join(lu["lineup_slots"]) or "not set", lu["configured"]))
    if lu.get("roster_capacity"):
        rows.append(("Roster size", str(lu["roster_capacity"]), True))
    rows.append(("Waivers", s["waivers"], True))
    return rows


def form_key(prefix: str, ctx_id: str, name: str) -> str:
    """A form widget's key for one league: switching leagues never carries one league's edits into another's form
    (cloud QA canon-history-1: League A's form showed League B's "5x5 Roto")."""
    tag = re.sub(r"[^A-Za-z0-9]", "", str(ctx_id or ""))[-16:] or "none"
    return f"{prefix}_{name}_{tag}"


def _only_changed(session: dict[str, Any], ctx_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Keep only the fields the user actually changed. The form shows a default for a setting the league never saved;
    sending it back would save that default (Owner QA 2026-12-23, B2: changing the window turned an Aggressive league
    into Balanced)."""
    try:
        from fantasy_league_context import ensure_fantasy_league_context_state

        ctx = (ensure_fantasy_league_context_state(session).get("contexts") or {}).get(ctx_id)
        current = los.read_official_settings(ctx) if isinstance(ctx, dict) else None
    except Exception:
        current = None
    if not isinstance(current, dict):
        return changes
    out = {}
    for key, value in changes.items():
        now = current.get(key)
        same = (los.normalize_style(value) == los.normalize_style(now)) if key == "projection_style" else value == now
        if not same:
            out[key] = value
    return out


def _request_review(session: dict[str, Any], ctx_id: str, prefix: str, points_league: bool) -> None:
    """on_click: gather the form's values into a pending change (nothing saved yet)."""
    def get(name: str) -> Any:
        return session.get(form_key(prefix, ctx_id, name))

    changes: dict[str, Any] = {"fantasy_format": get("format"), "projection_window": get("window"),
                               "projection_style": get("style")}
    if get("format") == "Points League":
        changes["points_weights"] = {k: get(f"pts_{k}") for k in los.POINT_STATS}
    else:
        changes["hitter_categories"] = list(get("cats") or [])
    changes = _only_changed(session, ctx_id, changes)
    session[_PENDING] = {"ctx_id": ctx_id, "changes": changes, "reason": str(get("reason") or ""),
                         "token": uuid.uuid4().hex}
    session.pop(_RESULT, None)


def _confirm(session: dict[str, Any], token: str, actor: str) -> None:
    pending = session.get(_PENDING) or {}
    if pending.get("token") != token:  # a second press, or a stale confirmation: never applied twice
        session[_RESULT] = {"ok": False, "message": "That change was already handled. Review it again if needed."}
        return
    session.pop(_PENDING, None)
    session[_RESULT] = los.save_official_settings(session, pending["ctx_id"], pending["changes"],
                                                  reason=pending.get("reason", ""), actor_name=actor)
    if session[_RESULT].get("ok"):
        # Show the stored values next time. Widget keys are never removed inside a callback (Streamlit is iterating
        # them); the form is reset at the start of the next render instead.
        session[_RESET_FORM] = pending["ctx_id"]


_RESET_FORM = "_lgs_reset_form_for"


def _reset_form_if_saved(session: dict[str, Any], prefix: str, ctx_id: str) -> None:
    if session.get(_RESET_FORM) != ctx_id:
        return
    session.pop(_RESET_FORM, None)
    for name in ("format", "cats", "window", "style", "reason", *[f"pts_{k}" for k in los.POINT_STATS]):
        session.pop(form_key(prefix, ctx_id, name), None)


def _cancel(session: dict[str, Any]) -> None:
    session.pop(_PENDING, None)
    session[_RESULT] = {"ok": True, "message": "Cancelled — nothing was changed."}


def _on_league_color_changed(session: dict[str, Any], ctx_id: str, widget_key: str) -> None:
    """Store the chosen color with the league (commissioner only; checked again here, not only by the widget)."""
    from fantasy_league_context import ensure_fantasy_league_context_state, upsert_league_context
    from league_identity import ACCENT_KEY, PALETTE

    ctx = (ensure_fantasy_league_context_state(session).get("contexts") or {}).get(ctx_id)
    choice = str(session.get(widget_key) or "")
    if not isinstance(ctx, dict) or choice not in PALETTE or not los.can_edit(session, ctx)[0]:
        return
    ctx = dict(ctx)
    ctx[ACCENT_KEY] = choice
    upsert_league_context(session, ctx)


def _render_league_color(st: Any, session: dict[str, Any], context: dict[str, Any], ctx_id: str, key_prefix: str,
                         allowed: bool) -> None:
    """The league's color (Owner QA 1.8): shown beside its name on every page; the commissioner can change it."""
    try:
        from league_identity import PALETTE, PALETTE_ORDER, accent_for
    except ImportError:
        return
    accent = accent_for(context)
    swatch = (f"<span style='display:inline-block;width:12px;height:12px;border-radius:3px;background:{accent['hex']};"
              f"vertical-align:middle'></span>")
    st.markdown(f"League color: {swatch} <b>{html.escape(accent['name'])}</b>", unsafe_allow_html=True)
    if not allowed:
        return
    key = form_key(key_prefix, ctx_id, "accent")
    if key not in session:
        session[key] = accent["key"]
    st.selectbox("Change league color", list(PALETTE_ORDER), format_func=lambda k: PALETTE[k]["name"], key=key,
                 on_change=_on_league_color_changed, args=(session, ctx_id, key))


def render_league_settings(st: Any, session: dict[str, Any], *, context: dict[str, Any] | None = None,
                           key_prefix: str = "lgs") -> None:
    if context is None:
        try:
            from fantasy_league_context import get_active_league_context

            context = get_active_league_context(session, respect_source_priority=False)  # the official Active League, never a running draft
        except ImportError:
            context = None
    if not isinstance(context, dict):
        st.caption("Set an Active League to see its official settings.")
        return
    ctx_id = str(context.get("league_context_id") or "")
    context = los.freshest(context)  # the latest official settings, even if this copy is a step behind
    s = los.read_official_settings(context)
    allowed, why = los.can_edit(session, context)
    lock = los.scoring_lock(context)

    st.caption("**Official league rules** — they apply to every manager in the league. Your own research choices "
               "(a page's window, a temporary Simulator setup, a saved strategy's settings) are separate and aren't "
               "changed here.")
    default_tag = " <span style='color:#b45309'>(default — not saved for this league)</span>"
    rows = "".join(f"<tr><td style='padding:2px 10px 2px 0;color:#475569'>{html.escape(k)}</td>"
                   f"<td style='padding:2px 0'><b>{html.escape(v)}</b>{'' if ok else default_tag}</td></tr>"
                   for k, v, ok in _summary_rows(s))
    st.markdown(f"<table style='font-size:0.92rem'>{rows}</table>", unsafe_allow_html=True)
    for note in los.legacy_notes(s):
        st.caption("ⓘ " + note)

    result = session.get(_RESULT)
    if isinstance(result, dict) and result.get("message"):
        (st.success if result.get("ok") else st.error)(result["message"])

    _render_league_color(st, session, context, ctx_id, key_prefix, allowed)

    if not allowed:
        st.caption(f"🔒 {why}")
        _history(st, s)
        return

    pending = session.get(_PENDING)
    if isinstance(pending, dict) and pending.get("ctx_id") == ctx_id:
        changes = los.normalize_changes(pending["changes"])
        changed = los.diff(s, changes)
        for f, v in changes.items():
            if f not in changed and not s["saved"].get(f):
                changed[f] = (None, v)
        errs = los.validate(s, changes)
        st.markdown("**Review the change**")
        if errs:
            st.error(" ".join(errs))
        elif not changed:
            st.info("Nothing would change — those are already the league's settings.")
        else:
            for f, (before, after) in changed.items():
                b = "default" if before is None else los.describe_value(f, before)
                st.markdown(f"- **{los.FIELD_LABELS[f]}:** {html.escape(b)} → **{html.escape(los.describe_value(f, after))}**")
            for c in los.consequences(context, changed):
                st.caption(c)
            if lock and any(f in changed for f in los.SCORING_FIELDS):
                st.error(lock)
        c1, c2 = st.columns(2)
        # Who changed it, as other managers see names in the league (the part before @, never the full e-mail).
        actor = str(session.get("_suite_auth_user_email") or "").split("@")[0]
        with c1:
            st.button("Confirm and save", key=f"{key_prefix}_confirm", type="primary", use_container_width=True,
                      disabled=bool(errs) or not changed, on_click=_confirm, args=(session, pending["token"], actor))
        with c2:
            st.button("Cancel", key=f"{key_prefix}_cancel", use_container_width=True, on_click=_cancel, args=(session,))
        return

    _reset_form_if_saved(session, key_prefix, ctx_id)  # safe here: the form's widgets aren't drawn yet this run
    st.markdown("**Change settings** (commissioner)")
    if lock:
        st.warning(lock + " Projection defaults can still be changed.")
    fmt = st.radio("Scoring format", list(los.FORMATS), index=list(los.FORMATS).index(s["fantasy_format"]),
                   key=form_key(key_prefix, ctx_id, "format"), horizontal=True, disabled=bool(lock))
    if fmt == "Points League":
        cols = st.columns(5)
        for i, stat in enumerate(los.POINT_STATS):
            with cols[i % 5]:
                st.number_input(f"{stat} pts", value=float(s["points_weights"].get(stat, 0.0)), step=0.5,
                                key=form_key(key_prefix, ctx_id, f"pts_{stat}"), disabled=bool(lock))
    else:
        st.multiselect("Scoring categories (3–8)", list(los.ROTO_CATEGORIES), default=s["hitter_categories"],
                       key=form_key(key_prefix, ctx_id, "cats"), disabled=bool(lock))
    c1, c2 = st.columns(2)
    with c1:
        st.selectbox("Projection window (seasons)", list(los.WINDOWS),
                     index=list(los.WINDOWS).index(s["projection_window"]), key=form_key(key_prefix, ctx_id, "window"))
    with c2:
        st.selectbox("Projection approach", list(los.STYLES), index=list(los.STYLES).index(s["projection_style"]),
                     key=form_key(key_prefix, ctx_id, "style"))
    st.text_input("Reason (shown in the league's settings history)", key=form_key(key_prefix, ctx_id, "reason"), max_chars=300)
    st.caption("Lineup positions and roster size: **Lineup & Trades → Lineup format** (commissioner). Waiver "
               "schedules aren't supported yet.")
    st.button("Review changes", key=f"{key_prefix}_review", on_click=_request_review,
              args=(session, ctx_id, key_prefix, fmt == "Points League"))
    _history(st, s)


def _history(st: Any, s: dict[str, Any]) -> None:
    hist = list(reversed(s.get("history") or []))
    if not hist:
        st.caption("No official changes recorded yet.")
        return
    with st.expander(f"Settings history ({len(hist)})"):
        for h in hist[:30]:
            parts = []
            for f, ch in (h.get("changes") or {}).items():
                b = "default" if ch.get("before") is None else los.describe_value(f, ch.get("before"))
                parts.append(f"{los.FIELD_LABELS.get(f, f)}: {b} → {los.describe_value(f, ch.get('after'))}")
            who = h.get("by") or "commissioner"
            from activity_time import format_display_datetime

            st.markdown(f"- **v{h.get('version')}** · {format_display_datetime(h.get('at'), fallback='—')} · "
                        f"{html.escape(who)} — " + html.escape("; ".join(parts))
                        + (f" _(reason: {html.escape(h['reason'])})_" if h.get("reason") else ""))
