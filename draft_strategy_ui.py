"""Draft Strategy Assistant page: the Global Queue (free) and Pro Draft Strategies (draft_strategy_pro_ui).

Everything here goes through draft_strategy_store, which checks sign-in and the
``draft_strategy_library`` capability itself, so this page never decides access on its own. The
draft settings shown are the canonical ones (League setup in Draft Room Simulator, projection
settings): this page reads them and links there instead of keeping its own copies.
"""

from __future__ import annotations

import action_icons as _icons

import time
from typing import Any

import draft_strategy_store as store

PAGE = "Draft Strategy Assistant"
ICON = "♟️"
APPROACH_LABELS = {
    "balanced": "Balanced (recommended)",
    "best_available": "Best player available",
    "value_based": "Value-based (value vs. draft cost)",
    "positional_scarcity": "Positional scarcity",
    "roster_aware": "Roster-aware (fill your needs)",
}
APPROACH_KEY = "draft_strategy_approach"
# Which saved strategy the working queue was last loaded from, and what it held then. The
# working queue and the saved snapshot are different things: this only says where the queue
# came from and whether it has been edited since.
LOADED_KEY = "_draft_strategy_loaded"
_SETTING_LABELS = (
    ("room_team_count", "Teams"),
    ("room_rounds", "Rounds"),
    ("room_format", "Scoring format"),
    ("room_window", "Projection window"),
    ("fantasy_draft_projection_style", "Projection style"),
)

# Messages to show on the next run, kept per browser session outside st.session_state (the
# same reason as ui_confirm: keys set by a callback did not reliably survive to render).
_FLASH: dict[str, tuple[str, str, float]] = {}


def _sid(st: Any) -> str:
    from ui_confirm import _session_id

    return _session_id(st)


def _flash(st: Any, level: str, text: str) -> None:
    if len(_FLASH) > 500:
        _FLASH.pop(next(iter(_FLASH)))
    _FLASH[_sid(st)] = (level, text, time.time())


def _show_flash(st: Any) -> None:
    item = _FLASH.pop(_sid(st), None)
    if item and time.time() - item[2] < 120:
        getattr(st, item[0], st.info)(item[1])


def _run(st: Any, fn, *args, ok: str = "", **kwargs) -> Any:
    try:
        out = fn(*args, **kwargs)
    except store.StrategyError as exc:
        _flash(st, "error", str(exc))
        return None
    if ok:
        _flash(st, "success", ok)
    return out


def _persist(st: Any) -> None:
    try:
        from baseball_persistent_state import force_save_baseball_state

        force_save_baseball_state(st, reason="draft_strategy_queue_loaded")
    except Exception:
        pass


def _access(st: Any, session: dict[str, Any]) -> tuple[bool, str, bool]:
    """(can_use, reason, is_pro) — the same checks the store applies."""
    import baseball_monetization as bm
    from baseball_monetization_ui import snapshot_for_run

    snapshot = snapshot_for_run(session)
    try:
        from suite_auth import is_anonymous_guest

        if is_anonymous_guest(session):
            return False, "Sign in to save and load draft strategies.", False
    except ImportError:
        pass
    if not bm.entitlement_for_capability(snapshot, store.CAPABILITY):
        return False, "Saved Draft Strategies are a Pro feature.", bool(snapshot.grants_pro)
    return True, "", bool(snapshot.grants_pro)


def _render_settings(st: Any, session: dict[str, Any]) -> None:
    # The settings in effect (owner requirement 2026-12-08): the Active League's own settings, or a clearly
    # labelled temporary Simulator override — not whatever the Simulator page last held.
    eff = None
    try:
        from fantasy_settings_context import differs_from_league, effective_fantasy_settings, sync_league_defaults

        sync_league_defaults(session, source_page="Draft Strategy Assistant")
        eff = effective_fantasy_settings(session)
    except Exception:
        eff = None
    ctx = store.current_draft_context(session)
    with st.container(border=True):
        import ui_hierarchy as u1

        if eff is not None:
            # Owner QA 2026-12-23: the league whose settings these are, by its own name; never the board it came from.
            _ident = {}
            if eff.source == "official":
                try:
                    from fantasy_context_source import active_league_identity

                    _ident = active_league_identity(session)
                except Exception:
                    _ident = {}
            if eff.source == "official":
                u1.section_heading(st, "⚙️", "Active League Settings")
                u1.identity_banner(st, "🏟️", (_ident.get("name") if _ident else "") or eff.league_name or "Active League",
                                   tag=("Active League · " + _ident["kind_label"]) if _ident else "Active League",
                                   pills=[f"My team: {_ident['my_team']}" if _ident.get("my_team") else "",
                                          f"{eff.team_count} teams" if eff.team_count else "",
                                          f"{eff.rounds} rounds" if eff.rounds else ""])
                if _ident.get("accent"):
                    st.markdown(f"<div style='height:4px;border-radius:2px;background:{_ident['accent']['hex']};margin:-4px 0 8px 0'></div>",
                                unsafe_allow_html=True)
            elif eff.source == "temporary":
                u1.section_heading(st, "⚙️", "Current Simulator Board")
                u1.identity_banner(st, "🧾", "Current Simulator Board", tag="Temporary Practice Context · Not a saved league",
                                   pills=[f"{eff.team_count} teams" if eff.team_count else "",
                                          f"{eff.rounds} rounds" if eff.rounds else ""])
            else:
                u1.section_heading(st, "⚙️", "App draft settings")
                u1.identity_banner(st, "🏟️", "No Active League", tag="App settings")
            left, right = st.columns(2)
            with left:
                u1.kv_grid(st, [("📊 Scoring", _scoring_label(eff)), ("🧩 Roster positions", _roster_label(session, eff))])
            with right:
                u1.kv_grid(st, [("🗓️ Projection window", f"{eff.projection_window} seasons"),
                                ("🔮 Projection approach", eff.projection_style)])
            scored = ([(f"{k} {v:g}", "") for k, v in list(eff.points_weights.items())[:10]] if eff.is_points
                      else [(str(c), "") for c in eff.categories])
            if scored:
                u1.section_label(st, "Points" if eff.is_points else "Scoring categories")
                u1.chips(st, scored)
            changed = differs_from_league(session)
            if changed:
                st.caption("Changed on a research page: " + "; ".join(changed) + ".")
                if st.button(f"Use {(_ident.get('name') if _ident else '') or eff.league_name or 'Active League'} settings",
                             key="draft_strategy_use_league_settings"):
                    from fantasy_settings_context import restore_league_defaults

                    restore_league_defaults(session, source_page="Draft Strategy Assistant")
                    st.rerun()
            st.caption({"official": "These are the Active League's official settings; change them in **Saved Draft Library → League settings**. "
                                    "Editing a strategy never changes them, and changing them never rewrites a saved strategy.",
                        "temporary": "The Current Simulator Board is in use (the Simulator override is on); nothing is saved to any league."}.get(
                eff.source, "No Active League: these are the app's draft settings. Choose a league in **Saved Draft Library**."))
        else:
            u1.section_heading(st, "⚙️", "Your draft settings")
            rows = [f"- **{label}:** {ctx[key]}" for key, label in _SETTING_LABELS if ctx.get(key) not in (None, "")]
            st.markdown("\n".join(rows) if rows else "No draft settings yet.")
            st.caption("These come from **Draft Room Simulator → League setup** and your projection settings; "
                       "change them there. Saved strategies remember the settings they were built with.")
        _render_strategy_settings_note(st, session, eff)
        current = session.get(APPROACH_KEY) if session.get(APPROACH_KEY) in store.APPROACHES else "balanced"
        st.selectbox(
            "Preferred approach",
            list(store.APPROACHES),
            index=list(store.APPROACHES).index(current),
            format_func=lambda v: APPROACH_LABELS.get(v, v),
            key=APPROACH_KEY,
            on_change=_approach_changed,
            args=(session,),
            help="The strategy's own preference for ranking picks. It is separate from the league's projection approach "
                 "(how projections are weighted) and is saved with each new strategy.",
        )


def _roster_label(session: dict[str, Any], eff: Any) -> str:
    """The Active League's roster positions as saved (never a default set)."""
    if getattr(eff, "source", "") != "official":
        return "Set on the Simulator board"
    try:
        from fantasy_league_context import get_active_league_context
        from league_official_settings import read_official_settings

        ctx = get_active_league_context(session, respect_source_priority=False)
        slots = (read_official_settings(ctx).get("lineup") or {}).get("lineup_slots") if isinstance(ctx, dict) else None
    except Exception:
        slots = None
    return " · ".join(slots) if slots else "Not set — the commissioner sets them in Lineup & Trades"


def _render_strategy_settings_note(st: Any, session: dict[str, Any], eff: Any) -> None:
    """Strategy Settings, kept apart from the league's: which strategy is being edited and whether it was built for
    other settings than the Active League's (Owner QA 2026-12-23)."""
    import ui_hierarchy as u1

    u1.section_heading(st, "♟️", "Strategy Settings")
    loaded = session.get(store.LOADED_KEY) if isinstance(session.get(store.LOADED_KEY), dict) else {}
    name = str(loaded.get("name") or "").strip()
    st.caption(f"Editing strategy: **{name}**" if name else "A new strategy (not saved yet).")
    if not name or eff is None:
        return
    try:
        built = ((store.get_strategy(session, str(loaded.get("id") or "")) or {}).get("context") or {}).get("effective_settings") or {}
    except Exception:
        built = {}
    if not built:
        return
    now = {"league": eff.league_name, "window": eff.projection_window, "format": eff.scoring_format, "style": eff.projection_style}
    diffs = [f"{label} {built.get(k)} (now {now.get(k)})" for k, label in
             (("league", "league"), ("window", "window"), ("format", "format"), ("style", "projection approach"))
             if built.get(k) not in (None, "") and str(built.get(k)) != str(now.get(k))]
    if diffs:
        st.caption("This strategy was built with different settings: " + "; ".join(diffs) + ". Its saved settings are kept as they are.")


def _scoring_label(eff: Any) -> str:
    """The scoring format as the league has it; "points" is added only when the label does not already say so."""
    fmt = str(getattr(eff, "scoring_format", "") or "").strip()
    if getattr(eff, "is_points", False):
        return fmt if "point" in fmt.lower() else (f"{fmt} · points" if fmt else "Points")
    return fmt or "Categories"


def _approach_changed(session: dict[str, Any]) -> None:
    from draft_strategy_in_draft import strategy_changed

    strategy_changed(session)


def loaded_strategy_state(session: dict[str, Any], queue: list[str]) -> dict[str, Any] | None:
    """``{"name", "id", "modified"}`` when the working queue came from a saved strategy."""
    loaded = session.get(LOADED_KEY)
    if not isinstance(loaded, dict) or not loaded.get("id"):
        return None
    return {**loaded, "modified": [q.lower() for q in queue] != [q.lower() for q in loaded.get("queue") or []]}


def _queue_action(st: Any, session: dict[str, Any], fn, *args) -> None:
    fn(session, *args)
    _persist(st)
    st.rerun()


def _render_queue(st: Any, session: dict[str, Any], *, drafted: set[str] | None = None,
                  backups: dict[str, list[str]] | None = None) -> list[str]:
    from draft_state import (
        move_queue_item_down,
        move_queue_item_to_top,
        move_queue_item_up,
        remove_player_from_user_draft_queue,
    )

    queue = store._queue(session)
    meta = session.get("_queue_player_meta") if isinstance(session.get("_queue_player_meta"), dict) else {}
    # Marks come from the active draft only (draft_queue_contract), never from a finished
    # Simulator board or the planning context's league rosters.
    try:
        from draft_queue_contract import draft_status_label, queue_draft_status

        draft_marks = queue_draft_status(session, queue)
    except ImportError:
        draft_marks = {}
    with st.container(border=True):
        import ui_hierarchy as u1

        u1.section_heading(st, "⭐", "Global Queue", suffix=f"{len(queue)} player{'s' if len(queue) != 1 else ''}")
        st.caption("Your general-purpose queue (free). Pro strategies below each keep their own queue; "
                   "they only meet this one when you copy or replace on purpose.")
        loaded = loaded_strategy_state(session, queue)
        if loaded:
            st.caption(f"Loaded from **{loaded['name']}**" + (
                " · edited since loading (the saved strategy is unchanged)" if loaded["modified"] else " · unchanged"))
        if not queue:
            st.caption("Your queue is empty. Add players with **⭐ Add to Queue** from the recommendations below, "
                       "the research pages or Draft Assistant, or replace it with a saved strategy.")
        for i, name in enumerate(queue):
            pos = str((meta.get(name.lower()) or {}).get("position") or "").strip()
            label = f"**{i + 1}. {name}**" + (f" · {pos}" if pos and pos != "—" else "")
            info = draft_marks.get(name.lower())
            if info:
                label += f" · ✓ {draft_status_label(info)}"
            alts = (backups or {}).get(name)
            if alts:
                label += f"  \nIf taken: {', '.join(alts)}"
            name_col, up_col, down_col, top_col, rm_col = st.columns([6, 1, 1, 1, 1])
            name_col.markdown(label)
            if up_col.button("", key=f"dsq_up_{i}_btn", icon=_icons.MOVE_UP, help="Move up",
                             disabled=i == 0, use_container_width=True):
                _queue_action(st, session, move_queue_item_up, i)
            if down_col.button("", key=f"dsq_down_{i}_btn", icon=_icons.MOVE_DOWN, help="Move down",
                               disabled=i == len(queue) - 1, use_container_width=True):
                _queue_action(st, session, move_queue_item_down, i)
            if top_col.button("", key=f"dsq_top_{i}_btn", icon=_icons.MOVE_TOP, help="Move to top",
                              disabled=i == 0, use_container_width=True):
                _queue_action(st, session, move_queue_item_to_top, i)
            if rm_col.button("", key=f"dsq_rm_{i}_btn", icon=_icons.REMOVE_FROM_LIST,
                             help="Remove from the Global Queue (saved strategies are not changed)",
                             use_container_width=True):
                _queue_action(st, session, remove_player_from_user_draft_queue, name)
        st.caption("A player drafted in a draft is marked there and stays in this queue for your other "
                   "drafts; drafting never changes a saved strategy.")
    return queue


def _queue_notes(session: dict[str, Any]) -> dict[str, str]:
    """The user's research notes for queued players (Pins & notes, and a loaded strategy's notes)."""
    try:
        from draft_queue_modes import notes_for

        return notes_for(session)
    except Exception:
        return {}


def _add_to_queue(st: Any, session: dict[str, Any], name: str, position: str = "", team: str = "") -> None:
    from draft_state import add_player_to_draft_queue

    _q, added = add_player_to_draft_queue(session, name)
    if added:
        try:
            from draft_ui import cache_queue_player_meta

            cache_queue_player_meta(session, name, {"position": position or "—", "team": team or "—"})
        except Exception:
            pass
        _persist(st)
        _flash(st, "success", f"⭐ Added **{name}** to your Global Queue.")
    else:
        _flash(st, "info", f"**{name}** is already in your Global Queue.")
    st.rerun()


def _render_team(st: Any, session: dict[str, Any], profile: dict[str, Any], pool: Any) -> None:
    """The team in the active league or draft: not the team a saved strategy is building."""
    import ui_hierarchy as u1
    from team_category_standing import STRONG, WEAK, split_teams, standings, team_board

    rows = []
    try:
        from fantasy_league_context import get_active_league_context
        from fantasy_season_results import scoring_categories

        context = get_active_league_context(session)
        mine, rivals = split_teams(team_board(context), pool, profile["team"])
        rows = standings(mine, rivals, scoring_categories(context)) if profile["roster"] else []
    except Exception:
        rows = []
    with st.container(border=True, key="draft_strategy_team"):
        u1.section_heading(st, "📈", "Your team and needs")
        needs = profile["position_needs"]
        u1.identity_banner(st, "🧢", profile["team"] or "No team selected",
                           pills=[f"{len(profile['roster'])} drafted",
                                  ("Open: " + ", ".join(needs)) if needs else "No open required slot"])
        if profile["roster"]:
            u1.section_label(st, "Roster")
            u1.people_rows(st, _roster_people(profile["roster"], pool, session))
        if rows:
            try:
                from stat_basis import draft_projection_basis

                st.caption(draft_projection_basis(session, context))  # Phase 3.1: the same basis line as Draft Assistant
            except Exception:
                pass
            weak, strong = [r for r in rows if r.level == WEAK], [r for r in rows if r.level == STRONG]
            if weak or strong:
                col_weak, col_strong = st.columns(2)
                for col, title, some, tone, mark in ((col_weak, "Needs work", weak, "warn", "⚠️"),
                                                     (col_strong, "Strengths", strong, "good", "✅")):
                    with col:
                        u1.section_label(st, title)
                        if some:
                            u1.chips(st, [(f"{mark} {r.sentence}", tone) for r in some], large=True)
                        else:
                            st.caption("None yet")
            even = [r.label for r in rows if r not in weak and r not in strong]
            if even:
                st.caption("About even: " + ", ".join(even) + ".")
            if weak:
                u1.callout(st, "Draft priorities:", "look for " + " and ".join(r.label for r in weak[:2]) + ".")
        elif profile["category_needs"]:
            u1.section_label(st, "Compared with the draft pool (projections)")
            u1.chips(st, [(f"⚠️ {c['label']} ({c['level'].lower()})", "warn") for c in profile["category_needs"]], large=True)
        elif not profile["roster"]:
            st.caption("Strengths and weaknesses appear once your team has drafted players.")


def _roster_people(names: list[str], pool: Any, session: Any = None) -> list[dict[str, Any]]:
    """Roster rows with position and photo. Photos use the app's shared headshot lookup (ids on file first, then a
    few cached MLB lookups per run, as the queues do); with no photo the row shows initials."""
    pos_by_name: dict[str, list[str]] = {}
    try:
        if pool is not None and "fullName" in pool.columns:
            from fantasy_position_eligibility import eligible_positions_from_row, format_positions
            from player_identity import resolve_player_rows

            for n, idx in zip(names, resolve_player_rows(pool, names)):
                if idx is not None:
                    text = format_positions(eligible_positions_from_row(pool.loc[idx]))
                    pos_by_name[n] = [p for p in text.split(", ") if p]
    except Exception:
        pos_by_name = {}
    out = []
    try:
        from player_photos import reset_queue_photo_budget

        if session is not None:
            reset_queue_photo_budget(session)
    except Exception:
        pass
    for n in names[:24]:
        photo = ""
        try:
            from player_photos import mlb_headshot_url, queue_photo_info

            info = queue_photo_info(session, n, None) if session is not None else {}
            url = str(info.get("headshot_url") or "")
            if not url and info.get("mlbam_id"):
                url = mlb_headshot_url(info.get("mlbam_id"), size=80) or ""
            photo = url.replace("d_people:generic:headshot:83:current.png/", "")  # no generic stand-in: initials show instead
        except Exception:
            photo = ""
        out.append({"name": n, "positions": list(pos_by_name.get(n) or []), "photo": photo})
    return out


def _drafting_now(session: dict[str, Any]) -> bool:
    """A Live Draft in progress or the Simulator override: general targets must still be available there."""
    from fantasy_context_source import is_live_draft_in_progress, simulator_board_sync_enabled

    return bool(is_live_draft_in_progress(session) or simulator_board_sync_enabled(session))


def _strategy_targets(st: Any, session: dict[str, Any], judge: Any, strategy_id: str, saved: bool) -> None:
    """Targets for a saved strategy: the whole player pool, judged by its own objectives (strategy_fit, as AMI)."""
    import strategy_fit as sf
    import strategy_player_ui as spu
    import ui_hierarchy as u1

    obj = judge.profile.saved_objectives
    u1.chips(st, [(f"♟️ For your strategy: {judge.name}", "good"), (f"🗓️ {judge.window} seasons", ""),
                  (f"📊 {judge.settings.scoring_format}", ""),
                  ("📍 Allowed: " + ", ".join(obj.eligible) if obj and obj.eligible else "📍 Every position allowed", "")]
             + ([("⭐ Prefers " + ", ".join(obj.positions), "")] if obj and obj.positions else []))
    choice = st.selectbox("Position", ["All positions", *(p for p in sf.POSITIONS if not (obj and obj.eligible) or p in obj.eligible)],
                          key=f"draft_strategy_target_pos_{strategy_id}", help="Only for this list. The strategy's saved positions do not change.")
    rows = sf.candidates(judge.ds, judge.profile, judge.queue, settings=judge.settings,
                         positions=() if choice == "All positions" else (choice,), limit=8)
    if not rows:
        st.caption("No player meets this strategy's requirements here. Lower a requirement or choose another position.")
    for i, r in enumerate(rows, 1):
        fit = sf.evaluate(judge.ds, judge.profile, judge.queue, r["player_id"], settings=judge.settings)
        info, add = st.columns([5, 2])
        info.markdown(f"**{i}. {r['name']}** · {'/'.join(r['positions'])} · {'★ ' if fit.fits else ''}{fit.label}  \n"
                      + sf.standout(judge.ds, judge.profile, judge.queue, r, settings=judge.settings))
        if add.button(f"Add to {judge.name}", key=f"dst_add_{strategy_id}_{r['player_id']}_btn", icon=_icons.ADD_TO_QUEUE,
                      use_container_width=True, disabled=not saved):
            ok, message = spu.add(session, strategy_id, r["name"])
            _flash(st, "success" if ok else "warning", message)
            st.rerun()
    if not saved:
        st.caption("Save this new strategy first; then you can add players from here.")
    n = len(judge.queue)
    st.caption(f"From every MLB hitter in the last {judge.window} seasons, judged by this strategy's objectives. Players on a team in your "
               "league, on the Simulator board, in your Global Queue or in another strategy are included: this plan is for a future draft. "
               f"Left out: the {n} player{'s' if n != 1 else ''} already in {judge.name}, and anyone who misses a requirement.")


def _render_targets(st: Any, session: dict[str, Any], pool: Any, available: Any, profile: dict[str, Any], queue: list[str]) -> None:
    import draft_strategy_plan as plan
    import strategy_player_ui as spu
    import ui_hierarchy as u1

    with st.container(border=True, key="draft_strategy_targets"):
        import ui_hierarchy as _u1

        _u1.section_heading(st, "🎯", "Recommended targets")
        saved = spu.strategies(session)
        chosen = spu.selected(session, saved) if saved else None
        if saved and chosen is None:
            # Owner 2026-12-13: never targets for a strategy the user didn't select (not the one open in the editor).
            st.caption("No strategy selected for the app: choose one with **Make this my selected strategy** to see "
                       "targets for it.")
        if chosen is not None:
            general = f"General targets for my {'draft' if _drafting_now(session) else 'Global Queue'}"
            source = st.radio("Recommend for", [f"My strategy: {chosen['name']}", general], horizontal=True, key="draft_strategy_target_source")
            if source != general:
                try:
                    _strategy_targets(st, session, spu.Judge(session, chosen, None), str(chosen["id"]), True)
                except Exception as exc:  # advice; the rest of the page must keep working
                    st.warning(f"Recommendations are unavailable right now ({type(exc).__name__}).")
                return
        drafting = _drafting_now(session)
        positions = ["All positions"] + list(plan.DEPTH_POSITIONS)
        needs = profile["position_needs"]
        default_pos = needs[0] if drafting and needs and needs[0] in positions else "All positions"
        choice = st.selectbox("Position", positions, index=positions.index(default_pos), key="draft_strategy_target_pos")
        source_pool = available if drafting else plan.whole_pool(pool)
        u1.chips(st, [("🔴 Still available in this draft" if drafting else "🌐 Every player", "good"), (f"📊 {profile['fantasy_format']}", ""),
                      (f"📍 {choice}", "")])
        targets = plan.recommended_targets(session, source_pool, profile, queue=queue,
                                           position="" if choice == "All positions" else choice, limit=8)
        if not targets:
            st.caption("No recommendations: the projection pool is empty or every remaining player is queued.")
        taken = {n.lower() for n in profile["drafted"]} if not drafting else set()
        for t in targets:
            info_col, add_col = st.columns([5, 2])
            bits = [t["position"]]
            if t["adp"] is not None:
                bits.append(f"ADP {t['adp']:.0f}")
            if t["fills_need"]:
                bits.append("fills a need of your team")
            if t["name"].lower() in taken:
                bits.append("on a team in your league")
            info_col.markdown(f"**{t['rank']}. {t['name']}** · " + " · ".join(bits)
                              + (f"  \n{t['reason']}" if t["reason"] else ""))
            if add_col.button("Add to Global Queue", key=f"dsq_add_{t['name']}_btn", icon=_icons.ADD_TO_QUEUE, use_container_width=True):
                _add_to_queue(st, session, t["name"], t["position"], t["team"])
        st.caption("Ranked by the same Decision Score as Draft Assistant, for your team and scoring format. "
                   + ("Drafted players are left out. " if drafting else "Players on teams in your league are included: this is for future drafts. ")
                   + "Players already in your Global Queue are left out. Nothing is added unless you choose it.")


def _render_plan(st: Any, session: dict[str, Any], pool_fn) -> dict[str, Any]:
    """Team needs, positional depth and explained targets. Returns what the queue panel reuses."""
    import draft_strategy_plan as plan

    out: dict[str, Any] = {"drafted": set(), "backups": {}}
    try:
        pool = pool_fn() if pool_fn is not None else None
    except Exception as exc:  # the plan is advice; the rest of the page must keep working
        st.warning(f"Recommendations are unavailable right now ({type(exc).__name__}).")
        return out
    profile = plan.team_profile(session, pool)
    available = plan.available_pool(session, pool, profile)
    queue = store._queue(session)
    out["drafted"] = {n.lower() for n in profile["drafted"]}
    out["backups"] = plan.backups_for_queue(available, queue)

    _render_team(st, session, profile, pool)
    _render_targets(st, session, pool, available, profile, queue)

    depth = plan.positional_depth(available)
    if depth:
        with st.expander("Positional depth: how many strong players are left at each position", expanded=False):
            st.dataframe(
                [{"Position": d["position"], "Top-150 players left": d["startable_left"],
                  "Best available": d["best_available"]} for d in depth],
                hide_index=True, use_container_width=True,
            )
            st.caption("Thin positions are worth addressing earlier; deep ones can wait.")

    return out


def render_draft_strategy_page(st: Any, session: dict[str, Any], *, pool_fn=None) -> None:
    """``pool_fn`` returns the canonical projection pool scored for the active team (optional)."""
    can_use, reason, is_pro = _access(st, session)
    if can_use:  # a deleted strategy stops being the Global Queue's "loaded from" source (KI-1)
        from draft_strategy_store import reconcile_loaded_strategy

        reconcile_loaded_strategy(session)
    from baseball_monetization_ui import pro_note_text

    if is_pro:
        st.caption(pro_note_text("draft_strategies", "included"))
    elif can_use:
        st.caption(pro_note_text("draft_strategies", "preview"))
    else:
        st.caption(pro_note_text("draft_strategies", "locked"))
    _show_flash(st)
    try:  # Command Center: the Global Queue's card moves only on a substantial change
        from baseball_strategy_activity import sync_queue_activity

        sync_queue_activity(session, store._queue(session))
    except Exception:
        pass
    _render_settings(st, session)
    plan_state = _render_plan(st, session, pool_fn) if pool_fn is not None else {}
    queue = _render_queue(st, session, drafted=plan_state.get("drafted"), backups=plan_state.get("backups"))
    if not can_use:
        if "Pro" in reason:  # E1: the standard lock (what it does + See Pro plans); no strategy data shown
            from baseball_monetization_ui import render_locked_feature

            render_locked_feature(st, session, "draft_strategies", key="draft_strategy_lock")
        else:  # signed out, or membership still loading
            with st.container(border=True):
                import ui_hierarchy as _u1s

                _u1s.section_heading(st, "📁", "Saved strategies")
                st.info(reason)
        return
    from draft_strategy_pro_ui import render_pro_strategies

    pool = None
    if pool_fn is not None:
        try:
            pool = pool_fn()
        except Exception:
            pool = None
    render_pro_strategies(st, session, pool=pool)
