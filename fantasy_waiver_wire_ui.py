"""Streamlit UI for Waiver Wire / Add-Drop Center — current-season stats driven."""

from __future__ import annotations

import action_icons as _icons

from collections import Counter
from typing import Any

import pandas as pd

from fantasy_league_context import (
    build_roster_stats_from_league_context,
    context_has_roster_slots,
    get_active_league_context,
    has_full_league_rosters,
    league_context_coverage_badge,
    league_context_type_badge,
)
from fantasy_waiver_wire import (
    WAIVER_PLANNER_ADD_KEY,
    WAIVER_PLANNER_DROP_KEY,
    WAIVER_POSITION_FILTER_OPTIONS,
    MAX_WAIVER_MOVE_PAIRS,
    add_pending_move_pair,
    apply_waiver_move_pairs,
    apply_waiver_position_filter,
    compute_waiver_recommendations,
    loaded_waiver_stats_pool,
    waiver_card_fields,
    waiver_open_slots,
    waiver_team_frames,
    build_category_standings_table,
    build_weakness_narrative,
    compute_add_drop_category_impact,
    compute_waiver_transaction_impact,
    filter_waiver_names_by_search,
    format_current_stat_line,
    format_projected_stat_line,
    format_league_rank_lines,
    get_pending_move_pairs,
    my_team_roster_dataframe,
    pop_waiver_tx_flash,
    remove_pending_move_pair,
    set_waiver_tx_flash,
    sync_waiver_roster_views,
    waiver_categories_for_context,
    waiver_display_stat_columns,
)
from waiver_plan import (
    SIDE_ADD,
    SIDE_DROP,
    STATUS_OK,
    WAIVER_PLAN_ACTIVE_SCOPE_KEY,
    WAIVER_PLAN_SEED_WIDGETS_KEY,
    add_planned,
    cancel_move_review,
    clear_plan_side,
    create_move_review,
    get_move_review,
    get_plan,
    migrate_legacy_plan,
    owner_lookup_for_context,
    pending_pairs,
    resolve_plan_scope,
    revalidate_plan,
    selection_signature,
    take_confirmed_review,
    validate_pairs_for_execution,
)

WAIVER_POSITION_FILTER_KEY = "waiver_position_filter"
WAIVER_MANUAL_ADD_KEY = "waiver_manual_add_select"
WAIVER_MANUAL_DROP_KEY = "waiver_manual_drop_select"


def _import_streamlit_main_attr(attr_name: str):
    """Prefer helpers from the running Streamlit __main__ app to avoid re-importing streamlit_app."""
    import sys

    main_mod = sys.modules.get("__main__")
    if main_mod is not None and hasattr(main_mod, attr_name):
        return getattr(main_mod, attr_name)
    from streamlit_app import __dict__ as _app_exports  # noqa: WPS433

    return _app_exports[attr_name]


_apply_waiver_position_filter = apply_waiver_position_filter  # shared with fantasy_read_api


def _player_names(df: pd.DataFrame) -> list[str]:
    if df is None or df.empty:
        return []
    for col in ("Player", "fullName", "player_name"):
        if col in df.columns:
            return sorted(df[col].dropna().astype(str).unique().tolist())
    return []


def _row_for_player(df: pd.DataFrame, name: str) -> pd.Series | None:
    if df is None or df.empty or not name:
        return None
    for col in ("Player", "fullName", "player_name"):
        if col not in df.columns:
            continue
        match = df[df[col].astype(str).str.strip() == str(name).strip()]
        if not match.empty:
            return match.iloc[0]
    return None


def _photo_helpers(st: Any) -> tuple[bool, Any, Any]:
    try:
        from player_photos import get_player_photo_info, inject_player_photo_styles, render_rec_card_photo_html

        inject_player_photo_styles(st)
        return True, get_player_photo_info, render_rec_card_photo_html
    except ImportError:
        return False, None, None


def _card_key(key_prefix: str, name: str) -> str | None:
    """Mobile M4 class hook for the card (phone CSS keeps it one compact row)."""
    try:
        from fantasy_mobile_layout import fantasy_card_key

        return fantasy_card_key(key_prefix, name)
    except ImportError:
        return None


def _render_player_card(
    st: Any,
    row: pd.Series,
    *,
    key_prefix: str,
    button_label: str,
    on_click,
    subtitle: str = "",
    args: tuple = (),
    button_key: str = "",
) -> None:
    use_photos, get_photo, render_photo = _photo_helpers(st)
    name = str(row.get("Player") or row.get("fullName") or "")
    team = str(row.get("MLB Team") or row.get("Team") or "—")
    pos = str(row.get("Primary Position") or row.get("Position") or "—")

    with st.container(border=True, key=_card_key(key_prefix, name)):
        c_photo, c_body, c_action = st.columns([1, 3, 1])
        with c_photo:
            if use_photos and get_photo and render_photo:
                photo_info = get_photo(full_name=name, row=row, use_api=True)
                st.markdown(render_photo(photo_info, alt=name), unsafe_allow_html=True)
        with c_body:
            st.markdown(f"**{name}**")
            st.caption(f"{team} · {pos}")
            current_line = format_current_stat_line(row)
            if current_line:
                st.caption(f"Current: {current_line}")
            projected_line = format_projected_stat_line(row)
            if projected_line:
                st.caption(f"Projected: {projected_line}")
            if subtitle:
                st.caption(subtitle)
        with c_action:
            safe_key = "".join(ch if ch.isalnum() else "_" for ch in name)[:40]
            st.button(
                button_label,
                key=button_key or f"{key_prefix}_{safe_key}",
                use_container_width=True,
                on_click=on_click,
                args=tuple(args),
                icon=_icons.CLEAR,
            )


def _render_add_player_card(
    st: Any,
    row: pd.Series,
    *,
    key_prefix: str,
) -> None:
    why = str(row.get("Why Add") or "").strip()
    use_photos, get_photo, render_photo = _photo_helpers(st)
    name = str(row.get("Player") or row.get("fullName") or "")
    team = str(row.get("MLB Team") or row.get("Team") or "—")
    pos = str(row.get("Primary Position") or row.get("Position") or "—")

    with st.container(border=True, key=_card_key(key_prefix, name)):
        c_photo, c_body, c_action = st.columns([1, 3, 1])
        with c_photo:
            if use_photos and get_photo and render_photo:
                photo_info = get_photo(full_name=name, row=row, use_api=True)
                st.markdown(render_photo(photo_info, alt=name), unsafe_allow_html=True)
        with c_body:
            st.markdown(f"**{name}**")
            st.caption(f"{team} · {pos}")
            if why:
                st.markdown(f"**Why Recommended:** {why}")
            current_line = format_current_stat_line(row)
            if current_line:
                st.caption(f"Current: {current_line}")
        with c_action:
            safe_key = "".join(ch if ch.isalnum() else "_" for ch in name)[:40]
            st.button(
                "Plan Add",
                key=f"{key_prefix}_{safe_key}",
                use_container_width=True,
                on_click=_on_plan_add_click,
                args=(name,),
                icon=_icons.PLAN_ADD,
            )


def _render_u1_waiver_answer(
    st: Any,
    *,
    needs: dict[str, Any],
    adds: pd.DataFrame,
    my_roster: pd.DataFrame,
    my_team: str,
    position_filter: str,
    open_slots: list[str],
    league_name: str,
    player_action_cb=None,
) -> None:
    """Your biggest needs, then the top three adds with why each helps. Buttons only plan or
    compare — a move happens only through Review Waiver Move, then Confirm Waiver Move."""
    import u1_answers as u1a
    import ui_hierarchy as u1

    where = "" if str(position_filter or "All positions") == "All positions" else f" at {position_filter}"
    u1.answer_card(
        st,
        u1a.needs_headline(needs),
        f"Best free agents for {my_team or 'your team'}{where}, picked for those needs from current-season stats.",
        kicker=" · ".join(x for x in ("Waiver wire", league_name) if x),
    )
    if open_slots:
        u1.chips(st, [(f"Open roster spot: {', '.join(str(s) for s in open_slots[:4])}", "warn")])
    from baseball_monetization_ui import render_pro_note

    render_pro_note(st, st.session_state, "waiver_intelligence", key="pro_waiver_personalized",
                    label="Personalized recommendations (standard picks and every add/drop stay Free)")
    if adds is None or adds.empty:
        st.info("No recommended adds for this filter. Try All positions under Explore more.")
        return
    for i, (_, row) in enumerate(adds.head(3).iterrows()):
        card = waiver_card_fields(row, my_roster)  # the same fields fantasy_read_api returns
        name, positions, team, why = card["player"], card["positions"], card["mlb_team"], card["why"]
        line, comparison = card["stat_line"], card["comparison"]
        # Not _card_key(): that prefix opts into the phone photo-card grid (48 px first column).
        card_key = "u1-waiver-top-" + str(i) + "-" + "".join(ch if ch.isalnum() else "-" for ch in name)[:40]
        with st.container(border=True, key=card_key):
            pos_html = "".join(f'<span class="u1-pos">{u1.esc(p.strip())}</span>' for p in positions.split(",") if p.strip())
            st.markdown(
                f'<div class="u1-card-title">{i + 1}. {u1.esc(name)} {pos_html}</div>'
                f'<div class="u1-muted">{u1.esc(team)}{" · " if team and line else ""}{u1.esc(line)}</div>'
                + (f'<div class="u1-card-body"><strong>Why this helps:</strong> {u1.esc(why)}</div>' if why else "")
                + (f'<div class="u1-muted">{u1.esc(comparison)}</div>' if comparison else ""),
                unsafe_allow_html=True,
            )
            safe_key = "".join(ch if ch.isalnum() else "_" for ch in name)[:40]
            # Full-width primary action, then two short secondary actions side by side (fits 360 px).
            st.button("Consider add", key=f"u1_waiver_consider_{i}_{safe_key}", type="primary",
                      use_container_width=True, on_click=_on_plan_add_click, args=(name,), icon=_icons.PLAN_ADD)
            if player_action_cb:
                try:
                    from mobile_foundation import mobile_wrap_row

                    row_ctx = mobile_wrap_row(st, f"u1-waiver-actions-{i}")
                except ImportError:
                    row_ctx = st.container()
                with row_ctx:
                    cols = st.columns(2)
                    cols[0].button(
                        "Compare",
                        key=f"u1_waiver_compare_{i}_{safe_key}",
                        use_container_width=True,
                        on_click=player_action_cb("Send to Comparison Tool", name),
                        icon=_icons.COMPARE,
                    )
                    cols[1].button(
                        "See trend",
                        key=f"u1_waiver_trend_{i}_{safe_key}",
                        use_container_width=True,
                        on_click=player_action_cb("Send to Trend Page", name),
                        icon=_icons.TREND,
                    )
    raw_notice = None
    try:
        raw_notice = st.session_state.get("waiver_action_notice")
    except Exception:
        raw_notice = None
    if isinstance(raw_notice, str) and raw_notice.strip():
        st.info(raw_notice)
    st.caption("“Consider add” puts the player in the move planner below. Nothing changes until you confirm a move.")


def _render_drop_player_card(
    st: Any,
    row: pd.Series,
    *,
    key_prefix: str,
    button_label: str,
) -> None:
    why = str(row.get("Why Drop") or "").strip()
    use_photos, get_photo, render_photo = _photo_helpers(st)
    name = str(row.get("Player") or row.get("fullName") or "")
    team = str(row.get("MLB Team") or row.get("Team") or "—")
    pos = str(row.get("Primary Position") or row.get("Position") or "—")

    with st.container(border=True, key=_card_key(key_prefix, name)):
        c_photo, c_body, c_action = st.columns([1, 3, 1])
        with c_photo:
            if use_photos and get_photo and render_photo:
                photo_info = get_photo(full_name=name, row=row, use_api=True)
                st.markdown(render_photo(photo_info, alt=name), unsafe_allow_html=True)
        with c_body:
            st.markdown(f"**{name}**")
            st.caption(f"{team} · {pos}")
            if why:
                st.markdown(f"**Why Drop:** {why}")
            current_line = format_current_stat_line(row)
            if current_line:
                st.caption(f"Current: {current_line}")
        with c_action:
            safe_key = "".join(ch if ch.isalnum() else "_" for ch in name)[:40]
            st.button(
                button_label,
                key=f"{key_prefix}_{safe_key}",
                use_container_width=True,
                on_click=_on_plan_drop_click,
                args=(name,),
                icon=_icons.PLAN_DROP,
            )


def _on_waiver_filter_changed(*_args, **_kwargs) -> None:
    """Persist waiver global filter toggle to baseball workspace state."""
    try:
        import streamlit as st
        from baseball_persistent_state import force_save_baseball_state

        force_save_baseball_state(st, reason="waiver_filter_changed")
    except Exception:
        pass


def _on_planner_pick_changed(*_args, **_kwargs) -> None:
    try:
        import streamlit as st
        from baseball_persistent_state import force_save_baseball_state

        force_save_baseball_state(st, reason="waiver_planner_pick")
    except Exception:
        pass


def _resolve_normalize_name_fn():
    try:
        from player_name_normalization import normalize_player_name_for_merge

        return normalize_player_name_for_merge
    except ImportError:
        from fantasy_league_context import normalize_player_key

        return normalize_player_key


def _resolve_waiver_stats_pool(session: dict[str, Any]) -> pd.DataFrame:
    return loaded_waiver_stats_pool(session)


def _planner_add_pick(session: dict[str, Any]) -> str:
    """The add for "Add to Pending Moves": the hand-picked add, else the first planned add."""
    manual = str(session.get(WAIVER_MANUAL_ADD_KEY) or "").strip()
    if manual:
        return manual
    scope, _team = _active_plan_scope(session)
    adds = [str(x.get("player") or "") for x in get_plan(session, scope)["adds"]]
    return next((a for a in adds if a), str(session.get(WAIVER_PLANNER_ADD_KEY) or "").strip())


def _planner_drop_pick(session: dict[str, Any]) -> str:
    """The drop for "Add to Pending Moves": the hand-picked drop, else the first planned drop."""
    manual = str(session.get(WAIVER_MANUAL_DROP_KEY) or "").strip()
    if manual:
        return manual
    scope, _team = _active_plan_scope(session)
    drops = [str(x.get("player") or "") for x in get_plan(session, scope)["drops"]]
    return next((d for d in drops if d), str(session.get(WAIVER_PLANNER_DROP_KEY) or "").strip())


def purge_waiver_action_widget_keys(session: dict[str, Any]) -> None:
    """Drop stale waiver button widget keys so Streamlit can bind callbacks safely."""
    for key in list(session.keys()):
        if not isinstance(key, str):
            continue
        if key in (
            "waiver_confirm_tx_btn",
            "waiver_save_pair_btn",
            "waiver_confirm_pending_btn",
            "waiver_review_tx_btn",
            "waiver_review_pending_btn",
            "waiver_review_confirm_btn",
            "waiver_review_cancel_btn",
            "waiver_plan_clear_adds_btn",
            "waiver_plan_clear_drops_btn",
        ):
            session.pop(key, None)
            continue
        if key.startswith("waiver_rm_pair_") and key.endswith("_btn"):
            session.pop(key, None)
            continue
        if key.startswith(
            ("waiver_rec_", "waiver_drop_", "waiver_planner_add_", "waiver_planner_drop_", "waiver_plan_rm_")
        ):
            if key.endswith("_btn") or "_btn_" in key:
                session.pop(key, None)


WAIVER_TX_CLEAR_WIDGETS_KEY = "_waiver_tx_clear_widgets"


def _request_waiver_widget_clear(session: dict[str, Any]) -> None:
    """Defer clearing widget-backed keys until the next render (before widgets exist)."""
    session[WAIVER_TX_CLEAR_WIDGETS_KEY] = True


def _apply_deferred_waiver_widget_clears(session: dict[str, Any]) -> None:
    """Clear waiver widget session keys before multiselect/selectbox widgets are created."""
    if not session.pop(WAIVER_TX_CLEAR_WIDGETS_KEY, False):
        return
    for key in (
        "waiver_tx_add_players",
        "waiver_tx_drop_players",
        "waiver_manual_add_select",
        "waiver_manual_drop_select",
    ):
        session.pop(key, None)


def _clear_waiver_tx_multiselects(session: dict[str, Any]) -> None:
    _request_waiver_widget_clear(session)


def _clear_manual_planner_widgets(session: dict[str, Any]) -> None:
    session.pop(WAIVER_PLANNER_ADD_KEY, None)
    session.pop(WAIVER_PLANNER_DROP_KEY, None)
    _request_waiver_widget_clear(session)


def _active_plan_scope(session: dict[str, Any]) -> tuple[str, str]:
    """(scope, team) the Waiver Wire page last rendered; resolved from the active league otherwise."""
    info = session.get(WAIVER_PLAN_ACTIVE_SCOPE_KEY)
    if isinstance(info, dict) and str(info.get("scope") or "").strip():
        scope = str(info.get("scope") or "")
        migrate_legacy_plan(session, scope)
        return scope, str(info.get("team") or "")
    try:
        context = get_active_league_context(session)
    except Exception:
        context = None
    managed = _managed_waiver_team(session, context)
    scope = resolve_plan_scope(session, context, managed)
    migrate_legacy_plan(session, scope)
    return scope, scope.partition("||")[2]


def _save_waiver_plan(reason: str) -> None:
    try:
        import streamlit as st
        from baseball_persistent_state import force_save_baseball_state

        force_save_baseball_state(st, reason=reason)
    except Exception:
        pass


def _plan_player(session: dict[str, Any], side: str, player_name: str, *, quiet_duplicate: bool = False) -> bool:
    name = str(player_name or "").strip()
    scope, team = _active_plan_scope(session)
    migrate_legacy_plan(session, scope)
    added, reason = add_planned(session, scope, side, name, source="waiver_wire")
    if added:
        session[WAIVER_PLAN_SEED_WIDGETS_KEY] = {"side": side, "player": name, "scope": scope}
        label = "planned adds" if side == SIDE_ADD else "planned drops"
        set_waiver_tx_flash(session, level="success", message=f"{name} added to your {label} for {team}.")
        _save_waiver_plan("waiver_planner_pick")
        return True
    if not (quiet_duplicate and "already in your" in reason):
        set_waiver_tx_flash(session, level="warning", message=reason)
    return False


def _on_plan_add_click(player_name: str, *_args, **_kwargs) -> None:
    import streamlit as st

    _plan_player(st.session_state, SIDE_ADD, player_name)


def _on_plan_drop_click(player_name: str, *_args, **_kwargs) -> None:
    import streamlit as st

    _plan_player(st.session_state, SIDE_DROP, player_name)


def _on_remove_planned_click(side: str, player_name: str, *_args, **_kwargs) -> None:
    import streamlit as st
    from waiver_plan import remove_planned

    session = st.session_state
    scope, _team = _active_plan_scope(session)
    if remove_planned(session, scope, side, player_name):
        for key, multi in ((WAIVER_MANUAL_ADD_KEY, "waiver_tx_add_players"), (WAIVER_MANUAL_DROP_KEY, "waiver_tx_drop_players")):
            if (side == SIDE_ADD) != (key == WAIVER_MANUAL_ADD_KEY):
                continue
            if str(session.get(key) or "") == str(player_name):
                session[key] = ""
            current = session.get(multi)
            if isinstance(current, list) and player_name in current:
                session[multi] = [x for x in current if x != player_name]
        _save_waiver_plan("waiver_planner_remove")


def _on_manual_add_select_changed(*_args, **_kwargs) -> None:
    import streamlit as st

    pick = str(st.session_state.get(WAIVER_MANUAL_ADD_KEY) or "").strip()
    if pick:
        _plan_player(st.session_state, SIDE_ADD, pick, quiet_duplicate=True)


def _on_manual_drop_select_changed(*_args, **_kwargs) -> None:
    import streamlit as st

    pick = str(st.session_state.get(WAIVER_MANUAL_DROP_KEY) or "").strip()
    if pick:
        _plan_player(st.session_state, SIDE_DROP, pick, quiet_duplicate=True)


def _on_clear_planner_add_click(*_args, **_kwargs) -> None:
    """Clear every planned add for this league/team."""
    import streamlit as st

    session = st.session_state
    session.pop(WAIVER_PLANNER_ADD_KEY, None)
    scope, _team = _active_plan_scope(session)
    clear_plan_side(session, scope, SIDE_ADD)
    session[WAIVER_MANUAL_ADD_KEY] = ""
    _on_planner_pick_changed()


def _on_clear_planner_drop_click(*_args, **_kwargs) -> None:
    """Clear every planned drop for this league/team."""
    import streamlit as st

    session = st.session_state
    session.pop(WAIVER_PLANNER_DROP_KEY, None)
    scope, _team = _active_plan_scope(session)
    clear_plan_side(session, scope, SIDE_DROP)
    session[WAIVER_MANUAL_DROP_KEY] = ""
    _on_planner_pick_changed()


WAIVER_MANAGE_TEAM_KEY = "waiver_manage_team"


def _managed_waiver_team(session: dict[str, Any], context: dict[str, Any] | None) -> str:
    """The unclaimed team the commissioner chose to act for, or "" for your own team."""
    chosen = str(session.get(WAIVER_MANAGE_TEAM_KEY) or "").strip()
    if not chosen or not isinstance(context, dict):
        return ""
    try:
        from fantasy_team_control import resolve_team_control

        return chosen if resolve_team_control(session, context, chosen).is_proxy else ""
    except ImportError:
        return ""


def _render_waiver_manage_team(st: Any, session: dict[str, Any], context: dict[str, Any], *, own_team: str) -> str:
    """Commissioner picks an unclaimed team to run waivers for; returns it, or ""."""
    try:
        from fantasy_team_control import manageable_teams
    except ImportError:
        return ""
    proxy = [c.team for c in manageable_teams(session, context) if c.is_proxy and c.team != own_team]
    if not proxy:
        session.pop(WAIVER_MANAGE_TEAM_KEY, None)
        return ""
    options = [own_team] + proxy if own_team else proxy
    if session.get(WAIVER_MANAGE_TEAM_KEY) not in options:
        session[WAIVER_MANAGE_TEAM_KEY] = options[0]
    import ui_hierarchy as ui

    # U3: commissioner controls sit in their own marked panel; the proxy notice stays visible.
    with ui.commissioner_panel(st):
        choice = st.selectbox(
            "Manage team",
            options,
            key=WAIVER_MANAGE_TEAM_KEY,
            format_func=lambda t: f"{t} (your team)" if t == own_team else f"{t} — unclaimed, commissioner",
            help="As commissioner you can make waiver moves for teams no manager has claimed yet.",
        )
    if choice and choice != own_team:
        ui.proxy_banner(st, f"Commissioner acting for {choice}", "Moves are logged as commissioner actions.")
        return choice
    return ""


REVIEW_SOURCE_TX = "tx"
REVIEW_SOURCE_PENDING = "pending"


def _current_tx_pairs(session: dict[str, Any]) -> tuple[list[dict[str, str]], str]:
    """Pairs from the Step 1 / Step 2 selectors, or ([], why-not)."""
    tx_adds = list(session.get("waiver_tx_add_players") or [])
    tx_drops = list(session.get("waiver_tx_drop_players") or [])
    if not tx_adds:
        return [], "Select at least one player to add."
    try:
        from fantasy_waiver_wire import waiver_roster_transaction_mode

        context = get_active_league_context(session)
        managed = _managed_waiver_team(session, context)
        roster_ctx = {**context, "my_team_name": managed} if (context and managed) else context
        my_roster = my_team_roster_dataframe(roster_ctx) if context else pd.DataFrame()
        tx_mode = waiver_roster_transaction_mode(context, len(_player_names(my_roster)))
    except ImportError:
        tx_mode = "add_drop"
    if tx_mode == "add_drop":
        if not tx_drops:
            return [], "Roster is full. Select a matching drop for each add."
        if len(tx_adds) != len(tx_drops):
            return [], "Adds and drops must match (Add 1/Drop 1 or Add 2/Drop 2)."
    elif tx_drops and len(tx_adds) != len(tx_drops):
        return [], "When dropping players, match the number of adds and drops."
    if len(tx_adds) > MAX_WAIVER_MOVE_PAIRS:
        return [], (
            f"At most {MAX_WAIVER_MOVE_PAIRS} add/drop pairs per transaction "
            "(Add 1/Drop 1 or Add 2/Drop 2)."
        )
    if tx_drops:
        pairs = [{"add_player": a, "drop_player": d} for a, d in zip(tx_adds, tx_drops)]
    else:
        pairs = [{"add_player": a, "drop_player": ""} for a in tx_adds]
    return pairs, ""


def _current_review_pairs(session: dict[str, Any], source: str) -> list[dict[str, Any]]:
    if source == REVIEW_SOURCE_PENDING:
        scope, _team = _active_plan_scope(session)
        return pending_pairs(session, scope)
    pairs, _ = _current_tx_pairs(session)
    return pairs


def _build_waiver_move_review(session: dict[str, Any], *, source: str, pairs: list[dict[str, Any]]) -> dict | None:
    """Revalidate ``pairs`` now and record a review; stale moves are flagged, not executed."""
    from fantasy_waiver_wire import _is_pitcher_add_blocked, waiver_roster_transaction_mode

    context = get_active_league_context(session)
    if not context:
        set_waiver_tx_flash(session, level="warning", message="No active league context.")
        return None
    try:
        from fantasy_waiver_wire import resolve_waiver_league_context

        hydrated = resolve_waiver_league_context(session)
        if isinstance(hydrated, dict):
            context = hydrated
    except Exception:
        pass
    scope, team = _active_plan_scope(session)
    if not scope or not team:
        set_waiver_tx_flash(session, level="warning", message="Claim your team in this league before making moves.")
        return None
    roster_df = my_team_roster_dataframe({**context, "my_team_name": team})
    tx_mode = waiver_roster_transaction_mode(context, len(_player_names(roster_df)))
    stats_pool = _resolve_waiver_stats_pool(session)
    executable, flagged = validate_pairs_for_execution(
        pairs,
        owner_of=owner_lookup_for_context(context),
        my_team=team,
        tx_mode=tx_mode,
        max_pairs=MAX_WAIVER_MOVE_PAIRS,
        pitcher_blocked=lambda name: _is_pitcher_add_blocked(context, name, stats_pool),
    )
    return create_move_review(
        session,
        scope,
        source=source,
        pairs=executable,
        flagged=flagged,
        signature=selection_signature(pairs),
    )


def _on_review_waiver_move_click(*_args, **_kwargs) -> None:
    """Step 3a: show exactly what the selected add/drop would do. Executes nothing."""
    import streamlit as st

    session = st.session_state
    pairs, why_not = _current_tx_pairs(session)
    if not pairs:
        cancel_move_review(session)
        set_waiver_tx_flash(session, level="warning", message=why_not)
        return
    _build_waiver_move_review(session, source=REVIEW_SOURCE_TX, pairs=pairs)


def _on_review_pending_waiver_moves_click(*_args, **_kwargs) -> None:
    """Review the saved pending pairs before any of them run. Executes nothing."""
    import streamlit as st

    session = st.session_state
    pairs = _current_review_pairs(session, REVIEW_SOURCE_PENDING)
    if not pairs:
        cancel_move_review(session)
        set_waiver_tx_flash(session, level="warning", message="No pending add/drop moves to confirm.")
        return
    _build_waiver_move_review(session, source=REVIEW_SOURCE_PENDING, pairs=pairs)


# Back-compat names: these buttons now open the review; only the review's Confirm executes.
_on_confirm_waiver_move_click = _on_review_waiver_move_click
_on_confirm_pending_waiver_moves_click = _on_review_pending_waiver_moves_click


def _on_cancel_waiver_review_click(*_args, **_kwargs) -> None:
    import streamlit as st

    cancel_move_review(st.session_state)


def _on_confirm_reviewed_moves_click(token: str = "", *_args, **_kwargs) -> None:
    """The only path that executes waiver moves: a reviewed, unchanged, one-time token."""
    import streamlit as st

    session = st.session_state
    review = get_move_review(session) or {}
    source = str(review.get("source") or "")
    scope, team = _active_plan_scope(session)
    pairs, reason = take_confirmed_review(
        session,
        str(token or ""),
        scope=scope,
        current_signature=selection_signature(_current_review_pairs(session, source)),
    )
    if pairs is None:
        set_waiver_tx_flash(session, level="warning", message=reason)
        return
    stats_pool = _resolve_waiver_stats_pool(session)
    managed = _managed_waiver_team(session, get_active_league_context(session))
    tx_result = apply_waiver_move_pairs(session, pairs, stats_pool=stats_pool, team=managed)
    _apply_waiver_tx_result(session, tx_result, stats_pool=stats_pool)


def _on_add_pending_pair_click(*_args, **_kwargs) -> None:
    import streamlit as st
    from fantasy_waiver_wire import add_pending_move_pair_with_reason

    session = st.session_state
    planner_add = _planner_add_pick(session)
    planner_drop = _planner_drop_pick(session)
    if not planner_add or not planner_drop:
        set_waiver_tx_flash(
            session,
            level="warning",
            message="Select both an add target and a drop player before saving a pending move.",
        )
        return
    _scope, team = _active_plan_scope(session)
    ok, reason = add_pending_move_pair_with_reason(
        session,
        add_player=planner_add,
        drop_player=planner_drop,
        category_impact=[],
        team=team,
    )
    if ok:
        _clear_manual_planner_widgets(session)
        set_waiver_tx_flash(
            session,
            level="success",
            message=f"Pending move saved: **Add {planner_add}** · **Drop {planner_drop}**",
        )
    else:
        set_waiver_tx_flash(
            session,
            level="error",
            message=reason or "Could not save pending move — check your active league context.",
        )


def _on_remove_pending_pair_click(pair_index: int, *_args, **_kwargs) -> None:
    import streamlit as st

    _scope, team = _active_plan_scope(st.session_state)
    remove_pending_move_pair(st.session_state, int(pair_index), team=team)


def _apply_waiver_tx_result(
    session: dict[str, Any],
    tx_result: dict,
    *,
    stats_pool: pd.DataFrame,
) -> None:
    normalize_name_fn = _resolve_normalize_name_fn()
    if tx_result.get("ok"):
        added = ", ".join(tx_result.get("added_players") or [])
        dropped = ", ".join(tx_result.get("dropped_players") or [])
        message = f"**Added:** {added or '—'}\n\n**Dropped:** {dropped or '—'}"
        warns = [str(w) for w in (tx_result.get("position_warnings") or []) if str(w).strip()]
        if warns:
            message = f"{message}\n\n" + "\n".join(warns)
        set_waiver_tx_flash(session, level="success", message=message)
        try:
            sync_waiver_roster_views(session, stats_pool=stats_pool, normalize_name_fn=normalize_name_fn)
        except Exception:
            pass
        _clear_waiver_tx_multiselects(session)
        return
    errors = [str(err) for err in (tx_result.get("errors") or []) if str(err).strip()]
    if errors:
        set_waiver_tx_flash(session, level="error", message="\n".join(errors))
        return
    set_waiver_tx_flash(
        session,
        level="error",
        message="Waiver move could not be applied. Check your add/drop selections and try again.",
    )


def _handle_waiver_tx_result(
    st: Any,
    session: dict[str, Any],
    tx_result: dict,
    *,
    stats_pool: pd.DataFrame,
    normalize_name_fn=None,
) -> None:
    if tx_result.get("ok"):
        added = ", ".join(tx_result.get("added_players") or [])
        dropped = ", ".join(tx_result.get("dropped_players") or [])
        message = f"**Added:** {added or '—'}\n\n**Dropped:** {dropped or '—'}"
        warns = [str(w) for w in (tx_result.get("position_warnings") or []) if str(w).strip()]
        if warns:
            message = f"{message}\n\n" + "\n".join(warns)
        set_waiver_tx_flash(session, level="success", message=message)
        try:
            sync_waiver_roster_views(session, stats_pool=stats_pool, normalize_name_fn=normalize_name_fn)
        except Exception:
            pass
        _request_waiver_widget_clear(session)
        st.rerun()
        return
    errors = [str(err) for err in (tx_result.get("errors") or []) if str(err).strip()]
    if errors:
        set_waiver_tx_flash(session, level="error", message="\n".join(errors))
        st.rerun()
        return
    set_waiver_tx_flash(
        session,
        level="error",
        message="Waiver move could not be applied. Check your add/drop selections and try again.",
    )
    st.rerun()


def _match_name(names: list[str], name: str) -> str:
    """``name`` as spelled in ``names`` (accent/case-insensitive), else ``name``."""
    from waiver_plan import player_identity

    target = player_identity(name)
    if name in names:
        return name
    return next((n for n in names if player_identity(n) == target), name)


def _row_for_planned(frames: tuple[pd.DataFrame | None, ...], name: str) -> pd.Series | None:
    """Row for a planned player from the first frame that has him (exact, then folded name)."""
    from waiver_plan import player_identity

    for df in frames:
        row = _row_for_player(df, name) if df is not None else None
        if row is not None:
            return row
    target = player_identity(name)
    for df in frames:
        if df is None or df.empty:
            continue
        for col in ("Player", "fullName", "player_name"):
            if col not in df.columns:
                continue
            match = df[df[col].astype(str).map(player_identity) == target]
            if not match.empty:
                return match.iloc[0]
    return None


def _planned_move_statuses(
    session: dict[str, Any],
    plan_scope: str,
    *,
    context: dict[str, Any],
    my_team: str,
    stats_pool: pd.DataFrame,
) -> tuple[dict[str, Any], dict[str, dict[str, dict[str, str]]]]:
    from fantasy_waiver_wire import _is_pitcher_add_blocked

    plan = get_plan(session, plan_scope)
    statuses = revalidate_plan(
        plan,
        owner_of=owner_lookup_for_context(context),
        my_team=my_team,
        pitcher_blocked=lambda name: _is_pitcher_add_blocked(context, name, stats_pool),
    )
    return plan, statuses


def _plan_option_lists(
    plan: dict[str, Any],
    statuses: dict[str, dict[str, dict[str, str]]],
    *,
    filtered_pool: pd.DataFrame,
    waiver_pool: pd.DataFrame,
    my_roster: pd.DataFrame,
) -> tuple[list[str], list[str]]:
    """Selector options: valid planned players first (even when a filter hides them), then the pool."""
    pool_names = _player_names(filtered_pool)
    all_pool_names = _player_names(waiver_pool)
    roster_names = _player_names(my_roster)
    planned_add_opts: list[str] = []
    for item in plan.get("adds") or []:
        name = str(item.get("player") or "")
        if (statuses["adds"].get(name) or {}).get("status") != STATUS_OK:
            continue
        resolved = _match_name(all_pool_names + pool_names, name)
        if resolved not in planned_add_opts:
            planned_add_opts.append(resolved)
    planned_drop_opts: list[str] = []
    for item in plan.get("drops") or []:
        name = str(item.get("player") or "")
        if (statuses["drops"].get(name) or {}).get("status") != STATUS_OK:
            continue
        resolved = _match_name(roster_names, name)
        if resolved not in planned_drop_opts:
            planned_drop_opts.append(resolved)
    add_options = planned_add_opts + [n for n in pool_names if n not in planned_add_opts]
    drop_options = planned_drop_opts + [n for n in roster_names if n not in planned_drop_opts]
    return add_options, drop_options


def _sanitize_and_seed_plan_widgets(
    session: dict[str, Any],
    plan_scope: str,
    *,
    add_options: list[str],
    drop_options: list[str],
) -> None:
    """Before the selectors exist: drop values no longer offered, then fill in a just-planned player."""
    for key, options in (("waiver_tx_add_players", add_options), ("waiver_tx_drop_players", drop_options)):
        current = session.get(key)
        if isinstance(current, list):
            kept = [x for x in current if x in options][:MAX_WAIVER_MOVE_PAIRS]
            if kept != current:
                session[key] = kept
    for key, options in ((WAIVER_MANUAL_ADD_KEY, add_options), (WAIVER_MANUAL_DROP_KEY, drop_options)):
        current = session.get(key)
        if current and current not in options:
            session[key] = ""
    seed = session.get(WAIVER_PLAN_SEED_WIDGETS_KEY)
    if not isinstance(seed, dict):
        return
    session.pop(WAIVER_PLAN_SEED_WIDGETS_KEY, None)
    if str(seed.get("scope") or plan_scope) != plan_scope:
        return
    side = str(seed.get("side") or "")
    options = add_options if side == SIDE_ADD else drop_options
    name = _match_name(options, str(seed.get("player") or ""))
    if name not in options:
        return
    session[WAIVER_MANUAL_ADD_KEY if side == SIDE_ADD else WAIVER_MANUAL_DROP_KEY] = name
    multi_key = "waiver_tx_add_players" if side == SIDE_ADD else "waiver_tx_drop_players"
    current = [x for x in (session.get(multi_key) or []) if x in options]
    if name not in current and len(current) < MAX_WAIVER_MOVE_PAIRS:
        current.append(name)
    session[multi_key] = current


def _render_planned_side(
    st: Any,
    *,
    side: str,
    plan: dict[str, Any],
    statuses: dict[str, dict[str, dict[str, str]]],
    frames: tuple[pd.DataFrame | None, ...],
    visible_names: set[str],
    position_filter: str,
) -> None:
    field = "adds" if side == SIDE_ADD else "drops"
    items = [x for x in (plan.get(field) or []) if str(x.get("player") or "")]
    st.markdown("**Planned adds**" if side == SIDE_ADD else "**Planned drops**")
    if not items:
        st.caption(
            "No planned adds yet. Use **Plan Add** on any player, or pick one in the planner below."
            if side == SIDE_ADD
            else "No planned drops yet. Use **Plan Drop** on one of your players, or pick one below."
        )
        return
    for i, item in enumerate(items):
        name = str(item.get("player") or "")
        status = statuses[field].get(name) or {}
        notes: list[str] = []
        if status.get("status") != STATUS_OK:
            notes.append(f"Needs attention: {status.get('reason') or 'no longer valid'} It will not be executed.")
        elif side == SIDE_ADD and name not in visible_names and str(position_filter or "All positions") != "All positions":
            notes.append(f"Hidden from the player pool by the {position_filter} filter; kept in your plan.")
        safe_key = "".join(ch if ch.isalnum() else "_" for ch in name)[:40]
        button_key = f"waiver_plan_rm_{field}_{i}_{safe_key}_btn"
        row = _row_for_planned(frames, name)
        if row is not None:
            row = row.copy()
            row["Player"] = name
            _render_player_card(
                st,
                row,
                key_prefix=f"waiver_plan_{field}",
                button_label="Remove",
                on_click=_on_remove_planned_click,
                args=(side, name),
                button_key=button_key,
                subtitle=" ".join(notes),
            )
            continue
        with st.container(border=True, key=f"waiver-plan-item-{field}-{i}-{safe_key}"):
            st.markdown(f"**{name}**")
            for note in notes:
                st.caption(note)
            st.button(
                "Remove",
                key=button_key,
                on_click=_on_remove_planned_click,
                args=(side, name),
                icon=_icons.REMOVE_FROM_LIST,
            )


def _render_move_review(st: Any, session: dict[str, Any], plan_scope: str, source: str) -> None:
    """The review step: exactly what Confirm would add/drop, with stale moves flagged."""
    review = get_move_review(session, plan_scope)
    if not review or str(review.get("source") or "") != source:
        return
    current = selection_signature(_current_review_pairs(session, source))
    if current != str(review.get("signature") or ""):
        cancel_move_review(session)
        st.info("Your selection changed, so the earlier review was cleared. Review the move again.")
        return
    pairs = list(review.get("pairs") or [])
    flagged = list(review.get("flagged") or [])
    with st.container(border=True, key=f"waiver-move-review-{source}"):
        st.markdown("**Review before confirming: nothing has changed on your roster yet.**")
        if pairs:
            st.markdown("Confirm will make exactly these moves:")
            for pair in pairs:
                add_name = str(pair.get("add_player") or "")
                drop_name = str(pair.get("drop_player") or "")
                drop_txt = f" · **Drop** {drop_name}" if drop_name else " · no drop (open roster spot)"
                st.markdown(f"- **Add** {add_name}{drop_txt}")
        for item in flagged:
            add_name = str(item.get("add_player") or "")
            drop_name = str(item.get("drop_player") or "")
            what = f"Add {add_name}" + (f" / Drop {drop_name}" if drop_name else "")
            st.warning(f"Not included: {what}. {item.get('reason') or ''}".strip())
        if pairs:
            st.button(
                "Confirm Waiver Move" if source == REVIEW_SOURCE_TX else "Confirm Pending Waiver Moves",
                key="waiver_review_confirm_btn",
                type="primary",
                on_click=_on_confirm_reviewed_moves_click,
                args=(str(review.get("token") or ""),),
                icon=_icons.ACCEPT,
            )
        else:
            st.caption("Nothing in this review can be executed. Fix or remove the flagged moves.")
        st.button("Cancel", key="waiver_review_cancel_btn", on_click=_on_cancel_waiver_review_click)


def render_waiver_wire_page(
    st: Any,
    session: dict[str, Any],
    *,
    current_stats_pool: pd.DataFrame,
    league_roster_stats: pd.DataFrame | None = None,
    normalize_name_fn=None,
    page_label_fn=None,
    player_action_cb=None,
) -> None:
    """``player_action_cb(action, player)`` (optional) returns a button callback that sends a
    player to Comparison / Trend; the app passes its own so this module never imports it."""
    context = get_active_league_context(session)
    if not context:
        st.warning(
            "No fantasy context available. Set a **Saved Active Draft** in Saved Draft Library, "
            "or enable a **temporary / unsaved** simulator or live board override there."
        )
        return

    try:
        from fantasy_roster_validation import (
            clear_waiver_position_correction,
            is_waiver_position_correction_active,
            waiver_correction_banner,
            WAIVER_CORRECTION_POSITION_KEY,
        )

        banner = waiver_correction_banner(session)
        if banner:
            st.info(banner)
            code = str(session.get(WAIVER_CORRECTION_POSITION_KEY) or "").strip().upper()
            if code and not str(session.get(WAIVER_POSITION_FILTER_KEY) or "").strip():
                session[WAIVER_POSITION_FILTER_KEY] = "DH/UTIL" if code == "DH" else code
            if st.button("Exit position correction", key="waiver_exit_position_correction"):
                clear_waiver_position_correction(session)
                session[WAIVER_POSITION_FILTER_KEY] = "All positions"
                st.rerun()
        elif is_waiver_position_correction_active(session):
            clear_waiver_position_correction(session)
    except ImportError:
        pass

    try:
        from fantasy_waiver_wire import resolve_waiver_league_context

        hydrated = resolve_waiver_league_context(session)
        if isinstance(hydrated, dict):
            context = hydrated
    except ImportError:
        pass

    try:
        from fantasy_league_identity import resolve_canonical_league_id
        from player_waiver_handoff import consume_waiver_wire_handoff_into_planner

        active_context_id = str(context.get("league_context_id") or "").strip()
        active_canonical_league_id = str(resolve_canonical_league_id(context) or "").strip()
        consume_waiver_wire_handoff_into_planner(
            session,
            active_context_id=active_context_id,
            active_canonical_league_id=active_canonical_league_id,
        )
    except ImportError:
        pass

    purge_waiver_action_widget_keys(session)

    flash = pop_waiver_tx_flash(session)
    if flash:
        level = str(flash.get("level") or "info")
        message = str(flash.get("message") or "")
        if message:
            if level == "success":
                st.success(message)
            elif level == "error":
                st.error(message)
            elif level == "warning":
                st.warning(message)
            else:
                st.info(message)

    my_team = ""
    try:
        from fantasy_league_team_ownership import resolve_account_fantasy_team

        my_team = str(resolve_account_fantasy_team(session, context) or "").strip()
    except ImportError:
        my_team = str(context.get("my_team_name") or "").strip()
    if not my_team:
        my_team = str(context.get("my_team_name") or "").strip()
    # Mobile M6: dropped — duplicates the "My team" line the Active League card
    # (fantasy_workflow_using_html, rendered earlier on this same page) already shows.

    stats_pool = current_stats_pool.copy() if current_stats_pool is not None else pd.DataFrame()
    if stats_pool.empty:
        st.warning(
            "**Current 2026 stats not loaded yet.** Open **League Standings**, "
            "load MLB API or CSV current-season stats, then return here."
        )
        return

    try:
        from fantasy_in_season_state import prepare_fantasy_in_season_hydration

        prepare_fantasy_in_season_hydration(session)
    except ImportError:
        pass

    league_df = league_roster_stats.copy() if league_roster_stats is not None and not league_roster_stats.empty else pd.DataFrame()
    session_roster = session.get("fantasy_current_roster_stats")
    if isinstance(session_roster, pd.DataFrame) and not session_roster.empty:
        league_df = session_roster.copy()
    elif league_df.empty and normalize_name_fn is not None:
        cached = stats_pool
        if isinstance(cached, pd.DataFrame) and not cached.empty and has_full_league_rosters(context):
            league_df = build_roster_stats_from_league_context(
                context,
                cached,
                normalize_name_fn=normalize_name_fn,
            )

    try:
        from fantasy_league_team_ownership import resolve_account_fantasy_team

        my_team = str(resolve_account_fantasy_team(session, context) or "").strip() or my_team
    except ImportError:
        my_team = str(context.get("my_team_name") or "").strip() or my_team
    if not my_team:
        my_team = str(context.get("my_team_name") or "").strip()
    proxy_team = _render_waiver_manage_team(st, session, context, own_team=my_team)
    if proxy_team:
        my_team = proxy_team
    # Planned moves belong to this league + team; callbacks read the scope rendered here.
    plan_scope = resolve_plan_scope(session, context, my_team)
    previous_scope = (session.get(WAIVER_PLAN_ACTIVE_SCOPE_KEY) or {}).get("scope") if isinstance(
        session.get(WAIVER_PLAN_ACTIVE_SCOPE_KEY), dict
    ) else ""
    session[WAIVER_PLAN_ACTIVE_SCOPE_KEY] = {"scope": plan_scope, "team": plan_scope.partition("||")[2]}
    if previous_scope and previous_scope != plan_scope:
        # Another league/team: never carry its selections or review into this one.
        cancel_move_review(session)
        _request_waiver_widget_clear(session)
    migrate_legacy_plan(session, plan_scope)
    league_df, my_roster = waiver_team_frames(context, league_df, my_team)

    waiver_cats = waiver_categories_for_context(context)
    ctx_id = str(context.get("context_id") or context.get("draft_id") or context.get("display_name") or "")
    stats_sig = str(len(stats_pool)) + ":" + str(tuple(stats_pool.columns[:8].tolist()))
    try:
        from fantasy_league_context import league_rosters_cache_sig

        league_sig = league_rosters_cache_sig(context)
    except ImportError:
        league_sig = str(len(league_df)) + ":" + str(my_team)
    cache_key = None
    cached_payload = None
    try:
        from fantasy_perf_cache import (
            get_cached_waiver_analysis,
            store_waiver_analysis,
            waiver_analysis_cache_key,
        )

        cache_key = waiver_analysis_cache_key(
            context_id=ctx_id,
            my_team=my_team,
            stats_sig=stats_sig,
            league_sig=league_sig,
            categories=tuple(waiver_cats),
        )
        cached_payload = get_cached_waiver_analysis(session, cache_key)
    except ImportError:
        pass

    if cached_payload:
        needs = dict(cached_payload.get("needs") or {})
        waiver_pool = cached_payload.get("waiver_pool")
        if not isinstance(waiver_pool, pd.DataFrame):
            waiver_pool = pd.DataFrame()
        adds_cached = cached_payload.get("adds")
        adds = adds_cached.copy() if isinstance(adds_cached, pd.DataFrame) else pd.DataFrame()
        drops_cached = cached_payload.get("drops")
        drops = drops_cached.copy() if isinstance(drops_cached, pd.DataFrame) else pd.DataFrame()
    else:
        computed = compute_waiver_recommendations(context, my_roster=my_roster, league_df=league_df,
                                                  stats_pool=stats_pool, categories=waiver_cats)
        needs, waiver_pool, adds, drops = (computed["needs"], computed["waiver_pool"], computed["adds"],
                                           computed["drops"])
        if cache_key is not None:
            try:
                from fantasy_perf_cache import store_waiver_analysis

                store_waiver_analysis(
                    session,
                    cache_key,
                    {
                        "needs": needs,
                        "waiver_pool": waiver_pool.copy() if not waiver_pool.empty else waiver_pool,
                        "adds": adds.copy() if not adds.empty else adds,
                        "drops": drops.copy() if not drops.empty else drops,
                    },
                )
            except ImportError:
                pass
    try:
        _has_slots = context_has_roster_slots(context)
    except Exception:
        _has_slots = False
    open_slots = waiver_open_slots(context, my_roster)

    import ui_hierarchy as u1

    # U1: answer first — your needs and the top adds — filled in once the filter is applied.
    answer_slot = st.container()
    u1.section_label(st, "Explore more · position filter, all recommendations, player pool and moves")
    st.caption(
        "Recommendations use **current-season MLB stats** for players in your league — "
        "not projections, draft rankings or draft-risk scores."
    )
    st.markdown("##### Position filter")
    position_filter = st.selectbox(
        "Filter available players by position",
        list(WAIVER_POSITION_FILTER_OPTIONS),
        key=WAIVER_POSITION_FILTER_KEY,
        help="Applies to recommendations, search, tables, and add/drop selectors. "
        "Lineup Assistant pre-sets this when you open Waiver Wire for an empty slot.",
    )
    filtered_pool = _apply_waiver_position_filter(waiver_pool, position_filter)
    adds = _apply_waiver_position_filter(adds, position_filter) if not adds.empty else adds
    with answer_slot:
        _render_u1_waiver_answer(
            st, needs=needs, adds=adds, my_roster=my_roster, my_team=my_team, position_filter=position_filter,
            open_slots=open_slots, league_name=str(context.get("league_name") or context.get("display_name") or ""),
            player_action_cb=player_action_cb,
        )

    st.markdown("##### Your category ranks")
    rank_lines = format_league_rank_lines(needs, categories=waiver_cats)
    if rank_lines:
        st.caption(" · ".join(rank_lines))
    cat_table = build_category_standings_table(needs, categories=waiver_cats)
    if not cat_table.empty:
        with st.expander("Category ranks", expanded=False):
            st.dataframe(cat_table, use_container_width=True, hide_index=True)
    for line in build_weakness_narrative(needs)[:2]:
        st.caption(line)

    _apply_deferred_waiver_widget_clears(session)

    try:
        from fantasy_waiver_wire import waiver_roster_transaction_mode

        tx_mode = waiver_roster_transaction_mode(context, len(_player_names(my_roster)))
    except ImportError:
        tx_mode = "add_drop"

    plan_team = plan_scope.partition("||")[2] or my_team
    plan, plan_statuses = _planned_move_statuses(
        session, plan_scope, context=context, my_team=plan_team, stats_pool=stats_pool
    )
    add_options, drop_options = _plan_option_lists(
        plan, plan_statuses, filtered_pool=filtered_pool, waiver_pool=waiver_pool, my_roster=my_roster
    )
    _sanitize_and_seed_plan_widgets(session, plan_scope, add_options=add_options, drop_options=drop_options)

    st.markdown("##### Your planned moves")
    st.caption(
        f"Saved for **{plan_team or 'your team'}** in this league and kept until you remove or execute them. "
        "Planned players stay listed even when the position filter hides them. "
        "Nothing changes on your roster until you review and confirm a move."
    )
    visible_names = set(_player_names(filtered_pool))
    _render_planned_side(
        st, side=SIDE_ADD, plan=plan, statuses=plan_statuses, frames=(waiver_pool, stats_pool),
        visible_names=visible_names, position_filter=position_filter,
    )
    if plan.get("adds"):
        st.button("Clear planned adds", key="waiver_plan_clear_adds_btn", on_click=_on_clear_planner_add_click)
    _render_planned_side(
        st, side=SIDE_DROP, plan=plan, statuses=plan_statuses, frames=(my_roster, stats_pool),
        visible_names=set(_player_names(my_roster)), position_filter=position_filter,
    )
    if plan.get("drops"):
        st.button("Clear planned drops", key="waiver_plan_clear_drops_btn", on_click=_on_clear_planner_drop_click)

    st.markdown("##### Make a move (add / drop)")
    if tx_mode == "add_only":
        st.caption(
            "**Roster has open spots.** Select waiver players to add without a drop. "
            "You can still drop players separately if you want to swap."
        )
    elif tx_mode == "cleanup_required":
        st.warning("Roster is over capacity. Drop players before adding more.")
    else:
        st.caption(
            "**Step 1:** Select waiver players to add (1–2). **Step 2:** Select roster players to drop "
            "(same count). **Step 3:** Review, then Confirm. Allowed: Add 1/Drop 1 or Add 2/Drop 2."
        )
    tx_adds = st.multiselect(
        "Players to ADD (waiver pool)",
        add_options,
        key="waiver_tx_add_players",
        placeholder="Choose 1–2 free agents…",
        max_selections=MAX_WAIVER_MOVE_PAIRS,
    )
    tx_drops = st.multiselect(
        "Players to DROP (your roster)",
        drop_options,
        key="waiver_tx_drop_players",
        placeholder="Choose 1–2 matching roster drops…",
        max_selections=MAX_WAIVER_MOVE_PAIRS,
    )
    if tx_adds or tx_drops:
        if tx_mode == "add_drop" and len(tx_adds) != len(tx_drops):
            st.warning(
                f"Select the same number of adds and drops "
                f"({len(tx_adds)} add(s) · {len(tx_drops)} drop(s)) — up to {MAX_WAIVER_MOVE_PAIRS} pairs."
            )
        elif len(tx_adds) > MAX_WAIVER_MOVE_PAIRS:
            st.warning(
                f"At most {MAX_WAIVER_MOVE_PAIRS} add/drop pairs per transaction (Add 1/Drop 1 or Add 2/Drop 2)."
            )
    if (
        tx_adds
        and len(tx_adds) <= MAX_WAIVER_MOVE_PAIRS
        and (tx_mode == "add_only" or (tx_drops and len(tx_adds) == len(tx_drops)))
    ):
        impact = compute_waiver_transaction_impact(
            my_roster,
            list(tx_adds),
            list(tx_drops),
            stats_pool=stats_pool,
            needs=needs,
            categories=tuple(waiver_cats),
        )
        impact_rows = impact.get("rows") or []
        if impact_rows:
            st.markdown("**Projected impact**")
            st.dataframe(pd.DataFrame(impact_rows), use_container_width=True, hide_index=True)
            gain = str(impact.get("biggest_gain") or "").strip()
            loss = str(impact.get("biggest_loss") or "").strip()
            bits: list[str] = []
            if gain:
                bits.append(f"Biggest gain: **{gain}**")
            if loss:
                bits.append(f"Biggest loss: **{loss}**")
            if bits:
                st.caption(" · ".join(bits))
    st.button(
        "Review Waiver Move",
        key="waiver_review_tx_btn",
        type="primary",
        on_click=_on_review_waiver_move_click,
        icon=_icons.ACCEPT,
    )
    _render_move_review(st, session, plan_scope, REVIEW_SOURCE_TX)

    try:
        from fantasy_waiver_wire import rostered_player_names
        from recommendation_player_diagnostics import (
            diagnose_recommendation_players,
            format_recommendation_diagnostic_line,
        )

        _waiver_rostered = rostered_player_names(context)
        _waiver_diag_rows = diagnose_recommendation_players(
            source_pool=stats_pool,
            available_pool=waiver_pool,
            recs=adds,
            drafted_or_rostered=_waiver_rostered,
            needed_positions=None,
            rec_limit=15,
            context=context,
            value_col="Expected Fantasy Value" if "Expected Fantasy Value" in stats_pool.columns else "HR",
            rank_col="Expected Fantasy Value" if "Expected Fantasy Value" in (waiver_pool.columns if not waiver_pool.empty else []) else "HR",
        )
        try:
            from page_diagnostics import suppress_inline_diagnostics
            from suite_workspace import developer_mode_checkbox_enabled

            _dev = bool(developer_mode_checkbox_enabled(st=st))
            if _dev and not suppress_inline_diagnostics(_dev):
                with st.expander("Top player recommendation diagnostics", expanded=False):
                    st.caption(
                        "Why top raw-value players (including Ohtani) are available, ranked, or excluded from waiver adds."
                    )
                    for _diag_row in _waiver_diag_rows:
                        st.markdown(format_recommendation_diagnostic_line(_diag_row))
        except ImportError:
            with st.expander("Top player recommendation diagnostics", expanded=False):
                st.caption(
                    "Why top raw-value players (including Ohtani) are available, ranked, or excluded from waiver adds."
                )
                for _diag_row in _waiver_diag_rows:
                    st.markdown(format_recommendation_diagnostic_line(_diag_row))
    except ImportError:
        pass

    st.markdown("##### All recommended adds")
    if adds.empty:
        st.info("No waiver recommendations yet — load current-season stats and check your league context.")
    else:
        for i, (_, row) in enumerate(adds.head(15).iterrows()):
            _render_add_player_card(st, row, key_prefix=f"waiver_rec_{i}")

    st.markdown("##### Recommended drops")
    if drops.empty:
        st.info("No drop candidates on your roster yet.")
    else:
        from waiver_plan import player_identity

        planned_drop_ids = {player_identity(x.get("player")) for x in plan.get("drops") or []}

        for i, (_, row) in enumerate(drops.head(15).iterrows()):
            name = str(row.get("Player") or row.get("fullName") or "")
            label = "Planned Drop" if player_identity(name) in planned_drop_ids else "Plan Drop"
            _render_drop_player_card(
                st,
                row,
                key_prefix=f"waiver_drop_{i}",
                button_label=label,
            )

    st.markdown("##### All available players")
    st.caption(
        f"{len(filtered_pool)} waiver-eligible players for **{position_filter}**. "
        "Search and sort in the table — use **Plan Add** cards above or the planner below."
    )
    search_query = st.text_input(
        "Search available players",
        key="waiver_pool_search",
        placeholder="Type a player name…",
    )
    if filtered_pool.empty:
        st.info("No waiver players match this position filter.")
    else:
        pool_view = filtered_pool.copy()
        if search_query:
            names = _player_names(pool_view)
            keep = set(filter_waiver_names_by_search(names, search_query))
            name_col = "Player" if "Player" in pool_view.columns else "fullName"
            if name_col in pool_view.columns:
                pool_view = pool_view[pool_view[name_col].astype(str).isin(keep)]
        disp_cols = [c for c in waiver_display_stat_columns(pool_view) if c in pool_view.columns]
        extra_cols = [c for c in ("Team", "Primary Position", "Position", "MLB Team") if c in pool_view.columns]
        for c in extra_cols:
            if c not in disp_cols:
                disp_cols.insert(0, c)
        _pool_view_display = pool_view[disp_cols].head(150)
        _pool_pin_cfg = {}
        try:
            from mobile_table_layout import pinned_identity_column_config

            _pool_pin_cfg = pinned_identity_column_config(
                st, _pool_view_display.columns, ("Player", "MLB Team", "Team", "Primary Position", "Position")
            )
        except ImportError:
            pass
        st.dataframe(
            _pool_view_display, use_container_width=True, hide_index=True, column_config=_pool_pin_cfg or None
        )

    st.markdown("##### Plan an add / drop by hand")
    st.caption(
        "Picking a player here also adds him to **Your planned moves** above. "
        "Pair an add with a drop to save it as a pending move."
    )
    manual_add_options = [""] + add_options
    manual_drop_options = [""] + drop_options
    manual_add_pick = st.selectbox(
        "Add player (waiver pool)",
        manual_add_options,
        key=WAIVER_MANUAL_ADD_KEY,
        format_func=lambda name: "Select a waiver add…" if not name else name,
        on_change=_on_manual_add_select_changed,
    )
    manual_drop_pick = st.selectbox(
        "Drop player (your roster)",
        manual_drop_options,
        key=WAIVER_MANUAL_DROP_KEY,
        format_func=lambda name: "Select a roster drop…" if not name else name,
        on_change=_on_manual_drop_select_changed,
    )
    planner_add = str(manual_add_pick or "").strip() or _planner_add_pick(session)
    planner_drop = str(manual_drop_pick or "").strip() or _planner_drop_pick(session)
    if planner_add or planner_drop:
        st.caption(
            f"Pending move to save: **Add** {planner_add or '—'} · **Drop** {planner_drop or '—'}"
        )
    add_row = _row_for_planned((waiver_pool, stats_pool), planner_add) if planner_add else None
    drop_row = _row_for_planned((my_roster,), planner_drop) if planner_drop else None
    impact = compute_add_drop_category_impact(
        add_row,
        drop_row,
        categories=list(needs.get("available_categories") or waiver_cats),
    )
    if impact:
        st.caption(f"**Category impact:** {', '.join(impact)}")
    st.button(
        "Add to Pending Moves",
        key="waiver_save_pair_btn",
        type="primary",
        on_click=_on_add_pending_pair_click,
        icon=_icons.PLAN_ADD,
    )

    st.markdown("##### Pending Add/Drop Moves")
    pairs = pending_pairs(session, plan_scope)
    if not pairs:
        st.caption("No pending add/drop pairs yet.")
    else:
        from waiver_plan import check_add, check_drop

        owner_of = owner_lookup_for_context(context)
        for i, pair in enumerate(pairs):
            add_name = str(pair.get("add_player") or "")
            drop_name = str(pair.get("drop_player") or "")
            impact_txt = ", ".join(pair.get("category_impact") or []) or "—"
            st.markdown(f"**Add:** {add_name}  ·  **Drop:** {drop_name}")
            st.caption(f"Category impact: {impact_txt}")
            stale = [
                reason
                for status, reason in (
                    check_add(add_name, owner_of=owner_of, my_team=plan_team),
                    check_drop(drop_name, owner_of=owner_of, my_team=plan_team),
                )
                if status != STATUS_OK
            ]
            if stale:
                st.warning("Needs attention: " + " ".join(stale) + " This move will not be executed.")
            st.button(
                "Remove pair",
                key=f"waiver_rm_pair_{i}_btn",
                on_click=_on_remove_pending_pair_click,
                args=(i,),
                icon=_icons.REMOVE_FROM_LIST,
            )
        st.button(
            "Review Pending Waiver Moves",
            key="waiver_review_pending_btn",
            type="primary",
            on_click=_on_review_pending_waiver_moves_click,
            icon=_icons.ACCEPT,
        )
        _render_move_review(st, session, plan_scope, REVIEW_SOURCE_PENDING)
