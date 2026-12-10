"""Draft Assistant: roster slots and priority overrides follow the authoritative fantasy context.

Owner QA (2026-11-28): the Danny vs Barry league uses C and 1B, yet Draft Assistant asked for SS and OF
because its slot config came from whatever Live Draft / Simulator setup was left in the session
(``resolve_draft_slot_config_from_session``), never from the active league. Position and category
overrides were also kept across contexts (a mock board's overrides leaked into the real league).

* ``resolve_draft_assistant_slot_config``: slots for the context Draft Assistant is actually using.
  - ``live_board`` (an in-progress Live Draft): that room's slots (unchanged).
  - ``simulator_board`` (Draft Simulator override ON): no mandatory slots — the standalone
    Simulator has none; positional priorities there are manual.
  - ``active_draft`` / ``research_context`` / ``none``: the active league's own ``roster_settings``;
    never a leftover Live/Simulator setup. No league roster → no slot requirements.
* ``reset_overrides_if_context_changed``: overrides belong to one context (source + league + team); a
  different context starts from automatic priorities again.
* ``position_options_for``: the league's slots first, then every other supported position, so any
  position can be chosen manually.
"""

from __future__ import annotations

from typing import Any

SUPPORTED_POSITIONS: tuple[str, ...] = ("C", "1B", "2B", "3B", "SS", "OF", "DH", "P")
CONTEXT_FP_KEY = "da_priorities_context_fp"  # saved with the choices it belongs to (an underscore key would not be)
POSITION_WIDGET_KEY = "draft_need_positions_auto"
POSITION_OVERRIDE_KEY = "da_position_needs_overridden"
POSITION_AUTO_SIG_KEY = "da_position_needs_auto_sig"
CATEGORY_OVERRIDES_KEY = "da_category_priority_overrides"
CATEGORY_WIDGET_PREFIX = "da_cat_priority_"


def _league_context(session: dict[str, Any]) -> dict[str, Any]:
    try:
        from fantasy_league_context import get_active_league_context

        ctx = get_active_league_context(session)
        return ctx if isinstance(ctx, dict) else {}
    except Exception:
        return {}


def resolve_draft_assistant_slot_config(session: dict[str, Any], mode: str) -> dict[str, Any]:
    """Normalized slot config for Draft Assistant's current context mode ({} = no required slots)."""
    if mode == "live_board":
        from live_draft_roster_slots import resolve_draft_slot_config_from_session

        return resolve_draft_slot_config_from_session(session)
    if mode == "simulator_board":
        return {}
    from fantasy_league_context import resolve_context_draft_slot_config

    try:
        return resolve_context_draft_slot_config(_league_context(session)) or {}
    except Exception:
        return {}


def context_fingerprint(session: dict[str, Any], mode: str) -> str:
    """Which context the priorities belong to: source mode + league + team (no names leave the session)."""
    league, team = "", ""
    if mode == "live_board":
        room = session.get("live_draft_room") if isinstance(session.get("live_draft_room"), dict) else {}
        league = str(room.get("draft_room_id") or "")
        team = str((room.get("config") or {}).get("your_team") or session.get("room_your_team") or "")
    elif mode != "simulator_board":
        ctx = _league_context(session)
        league = str(ctx.get("league_id") or ctx.get("league_context_id") or ctx.get("draft_id") or
                     ctx.get("league_name") or "")
        team = str(ctx.get("active_team") or ctx.get("team_name") or ctx.get("selected_team") or "")
    else:
        team = str(session.get("room_your_team") or "")
    return f"{mode}|{league}|{team}"


def clear_priority_overrides(session: dict[str, Any]) -> None:
    """Back to automatic positions and categories (the widgets refill from the automatic values)."""
    for key in (POSITION_WIDGET_KEY, POSITION_AUTO_SIG_KEY):
        session.pop(key, None)
    # Written as empty, not removed: the saved page state keeps the last value of a missing key.
    session[POSITION_OVERRIDE_KEY] = False
    session[CATEGORY_OVERRIDES_KEY] = {}
    for key in [k for k in list(session.keys()) if isinstance(k, str) and k.startswith(CATEGORY_WIDGET_PREFIX)]:
        session.pop(key, None)


def reset_overrides_if_context_changed(session: dict[str, Any], mode: str) -> bool:
    """Clear priority overrides made in another context. Returns True when it reset them."""
    fp = context_fingerprint(session, mode)
    prior = session.get(CONTEXT_FP_KEY)
    session[CONTEXT_FP_KEY] = fp
    if prior is None or prior == fp:
        return False
    clear_priority_overrides(session)
    return True


def manual_positions(session: dict[str, Any], selected: list[str] | None) -> list[str]:
    """Positions the user chose: recommendations are limited to them. Automatic ones only raise the score."""
    return [str(p) for p in selected or []] if session.get(POSITION_OVERRIDE_KEY) else []


def limit_to_positions(frame: Any, positions: list[str]) -> Any:
    """Players who qualify at one of these positions (any eligibility, not only the primary position)."""
    if not positions or frame is None or getattr(frame, "empty", True):
        return frame
    from draft_assistant_ranking import FLEX_CODES, player_position_tokens

    want = {"DH" if p in FLEX_CODES else p for p in positions}
    if "P" in want:
        want |= {"SP", "RP"}
    return frame[[bool(want & player_position_tokens(row)) for row in frame.to_dict("records")]].copy()


def position_options_for(slot_cfg: dict[str, Any] | None) -> list[str]:
    """The league's slot positions in slot order, then every other supported position."""
    ordered: list[str] = []
    if isinstance(slot_cfg, dict) and slot_cfg.get("slots"):
        try:
            from live_draft_roster_slots import position_codes_in_slot_order

            ordered = [str(p) for p in position_codes_in_slot_order(slot_cfg) if str(p).strip()]
        except Exception:
            ordered = []
    return list(dict.fromkeys(ordered + list(SUPPORTED_POSITIONS)))
