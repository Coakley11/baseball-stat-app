"""Which league a page is about, in one line, and its color (Owner QA Phase 1.7 / 1.8, 2026-12-23).

Every league-aware page shows the same identity: **league name · league type · My team**, plus "Currently managing: X"
when the user is acting for another team. The type comes from ``league_authority`` (ownership and membership, never
the name or draft origin). Temporary Simulator boards and Live Drafts are not the active league and are labelled as such
by their own cards (``fantasy_context_source``).

Color: each league stores ``accent_color`` (a key of ``PALETTE``) with the league itself, so it is the same on every
page, session and device (the league record is part of the account's saved state). A league is given the first color
no other league of the account uses when it is saved; older leagues without one show a color derived from their id
(stable, never random) until they are next saved. The color only accents the name; it never replaces it.
"""

from __future__ import annotations

import hashlib
from typing import Any, Mapping

# Accessible accents: each passes WCAG AA (>= 4.5:1) as text on white and is distinct from the others.
PALETTE: dict[str, dict[str, str]] = {
    "red": {"name": "Red", "hex": "#B3261E"},
    "green": {"name": "Green", "hex": "#1E6B34"},
    "blue": {"name": "Blue", "hex": "#1B4F9C"},
    "purple": {"name": "Purple", "hex": "#6B2FA0"},
    "teal": {"name": "Teal", "hex": "#00695C"},
    "orange": {"name": "Orange", "hex": "#A04100"},
    "indigo": {"name": "Indigo", "hex": "#303F9F"},
    "magenta": {"name": "Magenta", "hex": "#9C1C6B"},
}
PALETTE_ORDER = tuple(PALETTE)
ACCENT_KEY = "accent_color"


def _context_id(context: Mapping[str, Any]) -> str:
    return str(context.get("league_context_id") or "").strip()


def stable_fallback_accent(context: Mapping[str, Any] | None) -> str:
    """A color derived from the league id: the same on every load, for leagues saved before colors existed."""
    key = _context_id(context or {}) or str((context or {}).get("league_name") or "")
    digest = int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:8], 16)
    return PALETTE_ORDER[digest % len(PALETTE_ORDER)]


def accent_for(context: Mapping[str, Any] | None) -> dict[str, str]:
    """{key, name, hex} of the league's color."""
    key = str((context or {}).get(ACCENT_KEY) or "").strip().lower()
    if key not in PALETTE:
        key = stable_fallback_accent(context)
    return {"key": key, **PALETTE[key]}


def assign_accent(contexts: Mapping[str, Any] | None, context: dict[str, Any]) -> dict[str, Any]:
    """Give ``context`` a stored color if it has none: the first one no other league of the account uses."""
    if str(context.get(ACCENT_KEY) or "").strip().lower() in PALETTE:
        return context
    me = _context_id(context)
    used = {
        str((c or {}).get(ACCENT_KEY) or "").strip().lower()
        for cid, c in dict(contexts or {}).items()
        if isinstance(c, Mapping) and str(cid) != me
    }
    free = [k for k in PALETTE_ORDER if k not in used]
    context[ACCENT_KEY] = free[0] if free else stable_fallback_accent(context)
    return context


def league_identity(session: Mapping[str, Any] | None, context: Mapping[str, Any] | None,
                    *, managing_team: str = "") -> dict[str, Any]:
    """{name, kind, kind_label, my_team, managing_team, accent, line}."""
    if not isinstance(context, Mapping) or not context:
        return {}
    try:
        from fantasy_league_context import league_display_name

        name = league_display_name(dict(context)) or "League"
    except ImportError:
        name = str(context.get("league_name") or context.get("display_name") or "League")
    try:
        from league_authority import KIND_LABELS, league_kind

        kind = league_kind(context)
        kind_label = KIND_LABELS[kind]
    except Exception:
        kind, kind_label = "private", "Private Practice League"
    my_team = str(context.get("my_team_name") or "").strip()
    managing = str(managing_team or "").strip()
    if managing == my_team:
        managing = ""
    parts = [name, kind_label]
    if my_team:
        parts.append(f"My team: {my_team}")
    if managing:
        parts.append(f"Currently managing: {managing}")
    return {"name": name, "kind": kind, "kind_label": kind_label, "my_team": my_team, "managing_team": managing,
            "accent": accent_for(context), "line": " · ".join(parts)}


def identity_html(identity: Mapping[str, Any]) -> str:
    """The identity line as a small accented block (the name stays the primary signal; the color only accents it)."""
    if not identity:
        return ""
    import html

    accent = (identity.get("accent") or {}).get("hex") or "#1B4F9C"
    rest = " · ".join(p for p in (identity.get("kind_label"), f"My team: {identity.get('my_team')}" if identity.get("my_team") else "",
                                  f"Currently managing: {identity.get('managing_team')}" if identity.get("managing_team") else "") if p)
    return (
        f'<div class="league-identity" style="border-left:4px solid {accent};padding:2px 0 2px 10px;margin:2px 0 6px 0">'
        f'<span style="font-weight:700;color:{accent}">{html.escape(str(identity.get("name") or ""))}</span>'
        f'<span style="color:#475569"> · {html.escape(rest)}</span></div>'
    )


def render_active_league_identity(st: Any, session: Any) -> bool:
    """The Active League's identity line under a page title (Owner QA 1.7). Shown only while the page is using the
    saved Active League; a temporary Simulator board or a running Live Draft has its own label instead."""
    try:
        from fantasy_context_source import SOURCE_ACTIVE_DRAFT, active_league_identity, resolve_fantasy_context_source

        if resolve_fantasy_context_source(session).kind != SOURCE_ACTIVE_DRAFT:
            return False
        ident = active_league_identity(session)
    except Exception:
        return False
    if not ident:
        return False
    st.markdown(identity_html(ident), unsafe_allow_html=True)
    return True


def render_drafting_context_header(st: Any, session: Any, *, kind: str) -> None:
    """Simulator / Live Draft headers (Owner QA 2026-12-23): where the Draft button sends a player, and - separately - the
    named saved Active League in its own color. They are different contexts and are never shown as one."""
    import html

    if kind == "live":
        room = session.get("live_draft_room") if isinstance(session.get("live_draft_room"), dict) else {}
        name = str(((room or {}).get("config") or {}).get("league_name") or "").strip()
        board = f"Live Draft Room — {name}" if name else "Live Draft Room"
        note = "Drafting destination"
    else:
        board, note = "Current Simulator Board", "Drafting destination · temporary practice context, not a saved league"
    parts = [f'<div style="font-size:0.9rem;color:#334155"><b>{html.escape(board)}</b> · {html.escape(note)}</div>']
    try:
        from fantasy_context_source import active_league_identity

        ident = active_league_identity(session)
    except Exception:
        ident = {}
    if ident:
        accent = (ident.get("accent") or {}).get("hex") or "#1B4F9C"
        rest = " · ".join(p for p in (ident.get("kind_label"), f"My team: {ident.get('my_team')}" if ident.get("my_team") else "") if p)
        parts.append(
            f'<div style="font-size:0.85rem;border-left:4px solid {accent};padding-left:8px;margin-top:2px">'
            f'Active league (used by the fantasy pages): <span style="font-weight:700;color:{accent}">'
            f'{html.escape(str(ident.get("name") or ""))}</span><span style="color:#475569"> · {html.escape(rest)}</span></div>')
    st.markdown("".join(parts), unsafe_allow_html=True)
