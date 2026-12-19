"""League Discussion Room page body (Part 9), opened from the Live Draft setup page.

Desktop and phone share this layout (Streamlit columns stack on narrow screens). Everything shown is
decided on the server by ``league_discussion`` (membership) and the store query (private visibility).
The transcript refreshes in a small fragment every few seconds with an incremental read; it never
reruns the whole app and never touches Live Draft state.
"""

from __future__ import annotations

import html
import time
import uuid
from datetime import datetime, timezone
from typing import Any

import league_discussion as ld

MODE_KEY = "_league_discussion_open"
LEAGUE_ID_KEY = "_league_discussion_league_id"  # a specific league (from Draft Complete); else the active one
TO_KEY = "_league_discussion_to"
TO_LOST_KEY = "_league_discussion_to_lost"  # a chosen private recipient left the list: Send waits for a new choice
ANNOUNCE_KEY = "_league_discussion_announce"
ANNOUNCE_RESET_KEY = "_league_discussion_announce_reset"
UNSENT_KEY = "_league_discussion_unsent"
CLIENT_ID_KEY = "_league_discussion_client_id"
ERROR_KEY = "_league_discussion_error"
TRADE_ERROR_KEY = "_league_discussion_trade_error"
RULE_ERROR_KEY = "_league_discussion_rule_error"  # its own key: the Discussion tab renders first
INPUT_KEY = "league_discussion_input"
REFRESH_SEC = 3.0
PRESENCE_REFRESH_SEC = 15.0
RULES_REFRESH_SEC = 10.0
# Completed trades and the official rosters are re-read from the stored league on this cadence, so a manager who
# keeps the room open sees another manager's accepted trade without clicking anything (QA 2026-12-12, G7: the
# Trades tab was drawn once per full run and still said "No completed trades yet" minutes after the trade).
LEAGUE_REFRESH_SEC = 15.0

_CSS = """
<style>
.lgd-log {max-height: 420px; overflow-y: auto; border: 1px solid #d5dde5; border-radius: 8px; padding: 8px;
  background: #fbfcfd;}
.lgd-row {margin: 0 0 8px 0;}
.lgd-meta {font-size: 12px; color: #5a6f82;}
.lgd-text {font-size: 14px; white-space: pre-wrap; word-break: break-word;}
.lgd-private {border-left: 3px solid #2f5fb3; padding-left: 6px;}
.lgd-announce {background: #fff7d6; border: 1px solid #c9a227; border-radius: 6px; padding: 6px 8px; margin-bottom: 8px;}
.lgd-online {color: #1d7a3a;}
@media (prefers-color-scheme: dark) {
  .lgd-log {background: #14181d; border-color: #2a3139;}
  .lgd-meta {color: #9aa8b5;}
  .lgd-announce {background: #3a3110; border-color: #8a7420; color: #f3e6b8;}
}
</style>
"""


def is_open(session: dict[str, Any]) -> bool:
    return bool(session.get(MODE_KEY))


def _entry_diag(event: str, session: Any, **extra: Any) -> None:
    """LGD_ENTRY log line (no secrets): the room-entry click arriving, and each draft render's view of the room flag
    (2026-12-08: the commissioner's room didn't open from a running Solo draft in 2 of 3 cloud attempts)."""
    try:
        import json as _json
        import logging
        import time as _time

        row = {"event": event, "t": round(_time.time(), 2), "open": bool(session.get(MODE_KEY)), **extra}
        logging.getLogger("league_room_diag").warning("LGD_ENTRY %s", _json.dumps(row, sort_keys=True, default=str))
    except Exception:
        pass


def note_draft_render(session: Any, lifecycle: str) -> None:
    """Called by the Live Draft page before it decides between the room and the draft; logs only on a change."""
    state = f"{bool(session.get(MODE_KEY))}|{lifecycle}"
    if session.get("_lgd_entry_last") != state:
        session["_lgd_entry_last"] = state
        _entry_diag("draft_render", session, lifecycle=str(lifecycle))


def _open(session: dict[str, Any]) -> None:
    _entry_diag("open_clicked", session)
    session[MODE_KEY] = True
    # Entering from the setup page always starts on the active league (Saved Draft Library).
    session.pop(LEAGUE_ID_KEY, None)
    # Never remove a widget's key inside a callback: Streamlit is iterating its widget states then, and the
    # commissioner's entry crashed with "RuntimeError: dictionary changed size during iteration" (cloud QA
    # 2026-12-08). The picker's key is cleared at the start of the next render, before the picker is drawn.
    session[_RESET_PICK] = True
    session.pop(LIBRARY_SYNC_KEY, None)  # load this account's Shared Leagues once per visit


_RESET_PICK = "_lgd_reset_league_pick"


LIBRARY_SYNC_KEY = "_league_discussion_library_synced"
# This server process's identity: a "synced" mark restored from saved state (an earlier session or
# server) never counts, so a reload always loads the leagues again (QA run 8, 2026-12-01).
_PROCESS_MARK = uuid.uuid4().hex


def _browser_session_id(session: Any) -> str:
    """Streamlit's id for this browser connection (new on every reload); outside Streamlit, the object id."""
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        ctx = get_script_run_ctx()
        if ctx is not None and getattr(ctx, "session_id", ""):
            return str(ctx.session_id)
    except Exception:
        pass
    return str(id(session))


def ensure_library_leagues(session: dict[str, Any]) -> str:
    """Load this account's Shared Leagues into its library, exactly as Saved Draft Library does on render
    (QA 2026-12-01: straight after sign-in the room saw no leagues until the library page had been opened).
    Once per room visit in this browser session. Returns an error to show, or ""."""
    mark = session.get(LIBRARY_SYNC_KEY)
    browser = _browser_session_id(session)
    # The account is part of the mark (2026-12-07): after a reload the room could render once while still
    # signed out, load nothing and mark the visit done — then, after signing in on the same connection, the
    # mark matched and the leagues were never loaded ("Choose a Shared League first", QA run 9).
    account = str(session.get("_suite_auth_user_id") or "")
    if (isinstance(mark, dict) and mark.get("process") == _PROCESS_MARK and mark.get("session") == browser
            and mark.get("account", "") == account):
        return ""
    session[LIBRARY_SYNC_KEY] = {"process": _PROCESS_MARK, "session": browser, "account": account}
    try:
        from fantasy_shared_league_library_sync import materialize_owned_shared_leagues_for_session

        trace = materialize_owned_shared_leagues_for_session(session) or {}
    except Exception as exc:
        return f"Couldn't load your Shared Leagues ({type(exc).__name__})."
    errors = [e for e in trace.get("errors") or [] if "shared_doc_not_found" not in str(e)]
    return f"Some of your Shared Leagues couldn't be loaded ({len(errors)})." if errors else ""


def _official_active_id(session: dict[str, Any]) -> str:
    try:
        from fantasy_league_context import ensure_fantasy_league_context_state, get_active_league_context

        if get_active_league_context(session, respect_source_priority=False) is None:
            return ""
        return str(ensure_fantasy_league_context_state(session).get("active_league_context_id") or "")
    except Exception:
        return ""


def restore_account_active_league(session: dict[str, Any]) -> str:
    """After a reload + sign-in the session may have lost its Active League while the account still has one saved
    (2026-12-08: the cloud preference apply only restores a league that came from a saved draft, so a manager who
    joined a Shared League by invitation came back to "Choose a Shared League first"). Once the account's Shared
    Leagues are loaded, re-select the league the account saved — never guess. Returns the restored id or ""."""
    if _official_active_id(session) or not session.get("_suite_auth_user_id"):
        return ""
    try:
        from account_fantasy_preferences import _load_cloud_prefs
        from fantasy_league_context import activate_league_context, ensure_fantasy_league_context_state
        from fantasy_league_identity import resolve_canonical_league_id

        prefs = _load_cloud_prefs(session) or {}
        want_ctx = str(prefs.get("active_league_context_id") or "").strip()
        want_league = str(prefs.get("active_canonical_league_id") or "").strip()
        contexts = ensure_fantasy_league_context_state(session).get("contexts") or {}
        target = want_ctx if want_ctx in contexts else ""
        if not target and want_league:
            target = next((cid for cid, ctx in contexts.items() if isinstance(ctx, dict)
                           and str(resolve_canonical_league_id(ctx) or "") == want_league), "")
        if target and activate_league_context(session, target) is not None:
            return target
    except Exception:
        return ""
    return ""


_PENDING_RENDERS = "_lgd_restore_pending_renders"


def _restore_pending(session: dict[str, Any]) -> bool:
    """Signed in, but the workspace restore hasn't finished yet (a few renders at most, then the real reason)."""
    if not session.get("_suite_auth_user_id"):
        return False
    hydrate = session.get("_suite_post_auth_workflow_hydrate")
    done = bool(session.get("_suite_startup_canonical_sync_complete") or session.get("_suite_workflow_hydrated_this_run")
                or (isinstance(hydrate, dict) and hydrate.get("hydrated")))
    if done:
        session.pop(_PENDING_RENDERS, None)
        return False
    n = int(session.get(_PENDING_RENDERS) or 0) + 1
    session[_PENDING_RENDERS] = n
    return n <= 3


def _diag(session: dict[str, Any], access: Any, restored: str) -> None:
    """One log line per room render (no secrets): what the room saw when it chose a league."""
    try:
        import hashlib
        import json as _json
        import logging

        uid = str(session.get("_suite_auth_user_id") or "")
        hydrate = session.get("_suite_post_auth_workflow_hydrate")
        try:
            from fantasy_context_source import resolve_fantasy_context_source
            from fantasy_league_context import ensure_fantasy_league_context_state

            store = ensure_fantasy_league_context_state(session)
            contexts = store.get("contexts") or {}
            source = resolve_fantasy_context_source(session).kind
        except Exception:
            store, contexts, source = {}, {}, "?"
        row = {
            "signed_in": bool(uid), "uid": hashlib.sha256(uid.encode()).hexdigest()[:10] if uid else "",
            "startup_sync_complete": bool(session.get("_suite_startup_canonical_sync_complete")),
            "workflow_hydrated_this_run": bool(session.get("_suite_workflow_hydrated_this_run")),
            "post_auth_hydrated": bool(isinstance(hydrate, dict) and hydrate.get("hydrated")),
            "cloud_workspace_restored": bool(session.get("_cloud_workspace_restored")),
            "active_ctx_in_session": str(store.get("active_league_context_id") or ""),
            "active_ctx_exists": str(store.get("active_league_context_id") or "") in contexts,
            "official_active": _official_active_id(session),
            "effective_source": source,
            "shared_contexts": sum(1 for k in contexts if str(k).startswith("league:")),
            "restored_from_account": restored,
            "room_league": getattr(access, "league_id", "") if getattr(access, "ok", False) else "",
            "ok": bool(getattr(access, "ok", False)),
            "reason": "" if getattr(access, "ok", False) else str(getattr(access, "reason", ""))[:60],
        }
        session["_lgd_last_diag"] = row
        logging.getLogger("league_room_diag").warning("LGD_DIAG %s", _json.dumps(row, sort_keys=True))
    except Exception:
        pass


def _close(session: dict[str, Any]) -> None:
    session.pop(MODE_KEY, None)
    session.pop(LEAGUE_ID_KEY, None)


def render_entry_choice(st: Any, session: dict[str, Any]) -> None:
    """Two ways in from the Live Draft setup page."""
    from league_discussion_store import league_discussion_enabled

    if not league_discussion_enabled():
        session.pop(MODE_KEY, None)
        return
    c1, c2 = st.columns(2)
    with c1:
        st.button("Configure or Resume Live Draft", key="lgd_entry_draft", type="primary",
                  use_container_width=True, disabled=True,
                  help="You're here: set up a new draft or resume one below.")
    with c2:
        st.button("Enter League Discussion Room", key="lgd_entry_room", use_container_width=True,
                  on_click=_open, args=(session,),
                  help="Your active Shared League's permanent room: messages, announcements, rosters and trades.")


def _ts(value: Any) -> str:
    """A stored UTC time in the viewer's display zone ("8:06 AM" today, "Dec 9 · 8:06 AM" earlier this year), via the
    suite time standard (feature/timezone-display). Without it, the previous explicit-UTC label."""
    try:
        from activity_time import format_display_compact

        return format_display_compact(value, fallback="")
    except ImportError:
        pass
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc).strftime("%b %d %H:%M UTC")
    except ValueError:
        return ""


def _label(access: ld.RoomAccess, member_id: str) -> str:
    for m in access.members:
        if m["member_id"] == member_id:
            return f"{m['name']} — {m['team']}" if m["team"] else m["name"]
    return "Manager"


def transcript_html(access: ld.RoomAccess, rows: list[dict[str, Any]]) -> str:
    esc = html.escape
    out = ['<div class="lgd-log">']
    if not rows:
        out.append('<div class="lgd-meta">No messages yet. Start the conversation.</div>')
    for r in [x for x in rows if x.get("kind") != "rule"][-100:]:  # rule events show in the Rules tab
        sender = esc(str(r.get("sender_name") or "Manager"))
        team = esc(str(r.get("sender_team") or ""))
        meta = f"<strong>{sender}</strong>{' — ' + team if team else ''} · {esc(_ts(r.get('created_at')))}"
        cls = "lgd-row"
        if r.get("visibility") == "private":
            cls += " lgd-private"
            to = esc(_label(access, str(r.get("recipient_id") or "")))
            meta += f" · 🔒 private{' to ' + to if str(r.get('sender_id')) in access.viewer_ids else ' to you'}"
        if r.get("kind") == "announcement":
            meta = "📣 " + meta
        out.append(f'<div class="{cls}"><div class="lgd-meta">{meta}</div>'
                   f'<div class="lgd-text">{esc(str(r.get("body") or ""))}</div></div>')
    out.append("</div>")
    return "".join(out)


def check_recipient(session: dict[str, Any], ids: list[str]) -> bool:
    """A private recipient who is no longer offered is never quietly replaced by Everyone: the choice is cleared and
    Send waits until the user chooses again. Returns whether the user must choose."""
    chosen = str(session.get(TO_KEY) or "")
    if chosen and chosen not in ids:
        session[TO_KEY] = ""
        session[TO_LOST_KEY] = True
    return bool(session.get(TO_LOST_KEY))


def _recipient_confirmed(session: dict[str, Any]) -> None:
    session.pop(TO_LOST_KEY, None)


def send_label(access: ld.RoomAccess, recipient_id: str, announcing: bool) -> str:
    """The Send button names where the message goes, so a private message is never sent to everyone by mistake."""
    if announcing:
        return "Post announcement to everyone"
    if recipient_id:
        return f"Send privately to {_label(access, recipient_id)}"
    return "Send to everyone"


def _send(session: dict[str, Any]) -> None:
    text = str(session.get(INPUT_KEY) or "")
    if not text.strip():
        return
    if session.get(TO_LOST_KEY) and not session.get(ANNOUNCE_KEY):  # never fall back to Everyone on its own
        session[ERROR_KEY] = "Choose who this message goes to first. Nothing was sent."
        return
    client_id = str(session.get(CLIENT_ID_KEY) or "") or uuid.uuid4().hex
    session[CLIENT_ID_KEY] = client_id
    ok, err, _ = ld.post(session, text, recipient_id=str(session.get(TO_KEY) or ""),
                         announcement=bool(session.get(ANNOUNCE_KEY)), client_message_id=client_id)
    if ok:
        session[INPUT_KEY] = ""  # a callback runs before the widget is drawn again
        session.pop(CLIENT_ID_KEY, None)
        if session.get(ANNOUNCE_KEY):
            session[ANNOUNCE_KEY] = False
    else:
        session[ERROR_KEY] = err  # the typed text stays in the box


def _remove(session: dict[str, Any], message_id: str) -> None:
    ok, err = ld.delete(session, message_id)
    if not ok:
        session[ERROR_KEY] = err


def _open_trade_center(session: dict[str, Any]) -> None:
    session["_lineup_focus_trade_center"] = True
    session["_navigate_to_page"] = "Trade Center"


def running_draft_note(session: Any) -> str:
    """A plain notice when the user's Live Draft is still running on a pick clock (owner 2026-12-08: say so; the draft
    is not paused, ended or changed by visiting the room)."""
    room = session.get("live_draft_room")
    if not isinstance(room, dict):
        return ""
    status = str(room.get("status") or "")
    cfg = room.get("config") if isinstance(room.get("config"), dict) else {}
    name = str(cfg.get("league_name") or room.get("league_name") or "your Live Draft").strip()
    try:
        secs = int(cfg.get("timer_seconds") or 0)
    except (TypeError, ValueError):
        secs = 0
    if status == "in_progress" and secs > 0:
        return (f"⏱ **{html.escape(name)}** is still running: its {secs}-second pick clock keeps counting while you're "
                "here, and picks that come due are made when you go back (as on any other page). "
                "**Back to Live Draft** returns to it.")
    if status == "paused":
        return f"⏸ **{html.escape(name)}** is paused — it stays exactly where it is until you resume it."
    return ""


def _running_draft_note(st: Any, session: dict[str, Any]) -> None:
    note = running_draft_note(session)
    if note:
        st.info(note)


def render_league_discussion_room(st: Any, session: dict[str, Any]) -> None:
    from league_discussion_store import league_discussion_enabled

    if not league_discussion_enabled():
        session.pop(MODE_KEY, None)
        return
    if session.pop(_RESET_PICK, False):
        session.pop("lgd_league_pick", None)  # safe here: the picker hasn't been drawn in this run yet
    st.markdown(_CSS, unsafe_allow_html=True)
    top = st.columns([3, 1])
    with top[1]:
        st.button("Back to Live Draft", key="lgd_back", on_click=_close, args=(session,),
                  use_container_width=True,
                  help="Back to your draft. A timed draft's pick clock keeps running while you're in the room.")
    _running_draft_note(st, session)
    library_err = ensure_library_leagues(session)
    if library_err:
        st.warning(library_err)
    restored = restore_account_active_league(session)
    _league_picker(st, session)
    access = ld.resolve_room(session, str(session.get(LEAGUE_ID_KEY) or ""))
    _diag(session, access, restored)
    with top[0]:
        st.markdown(f"### 💬 {html.escape(access.league_name) if access.ok else 'League Discussion Room'}")
    if not access.ok:
        if access.reason.startswith("Choose a Shared League") and _restore_pending(session):
            st.info("Loading your league… (your workspace is still being restored after sign-in)")
            return
        st.info(access.reason)
        return
    _active_league_note(st, session, access)
    flash = session.pop("_lgd_switch_flash", "")
    if flash:
        st.success(flash)
    from league_discussion_store import get_league_discussion_store, store_mode

    store = get_league_discussion_store()
    if store_mode(store) != "league database":
        st.warning("League messages are being saved on this device only (no cloud storage configured). "
                   "Other managers won't see them.")
    online = _presence_line(st, session, access, store, draw=False)  # for the Rosters tab

    # Refreshes on its own (QA 2026-12-01: a manager who arrived after you opened the room never showed online).
    @st.fragment(run_every=PRESENCE_REFRESH_SEC)
    def _presence() -> None:
        _presence_line(st, session, access, store)

    _presence()

    tab_chat, tab_standings, tab_rosters, tab_trades, tab_rules = st.tabs(
        ["Discussion", "Standings", "Rosters", "Trades", "Rules"])
    with tab_chat:
        _render_discussion(st, session, access)
    with tab_standings:
        _render_standings(st, access)
    with tab_rosters:
        _render_rosters_live(st, session, access, online)
    with tab_trades:
        _render_trades(st, session, access)
    with tab_rules:
        _render_official_settings(st, session, access)
        _render_rules(st, session, access)


def _render_official_settings(st: Any, session: dict[str, Any], access: ld.RoomAccess) -> None:
    """The league's official settings (scoring, projections, lineup), shared with Saved Draft Library — read-only for
    managers, changeable by the commissioner (owner 2026-12-08). Absent until that module is merged."""
    try:
        from fantasy_league_context import get_league_context
        from league_settings_ui import render_league_settings
    except ImportError:
        return
    ctx_id = next((c[2] for c in league_choices(session) if c[0] == access.league_id), "")
    ctx = get_league_context(session, ctx_id) if ctx_id else None
    if not isinstance(ctx, dict):
        return
    with st.expander("⚙️ Official league settings — scoring, projections, lineup", expanded=False):
        render_league_settings(st, session, context=ctx, key_prefix="lgd_lgs")


def presence_names(access: ld.RoomAccess, online: set[str]) -> list[str]:
    return [f"{'🟢' if m['member_id'] in online else '⚪'} {m['name']}{' — ' + m['team'] if m['team'] else ''}"
            for m in access.members]


def _presence_line(st: Any, session: dict[str, Any], access: ld.RoomAccess, store: Any, *, draw: bool = True) -> set[str]:
    """Heartbeat (throttled), read who's online, and (when drawing) show the Members line. Errors are shown."""
    ld.heartbeat(session, access=access, store=store)
    try:
        online = ld.online_member_ids(store.presence(access.league_id))
    except Exception as exc:
        online = set()
        if draw:
            st.warning(f"Couldn't load who's online ({type(exc).__name__}).")
    if draw:
        presence_err = session.get(ld.PRESENCE_ERROR_KEY)
        if presence_err:
            st.warning(presence_err)
        st.caption("Members: " + " · ".join(presence_names(access, online)))
    return online


def _render_discussion(st: Any, session: dict[str, Any], access: ld.RoomAccess) -> None:
    @st.fragment(run_every=REFRESH_SEC)
    def _log() -> None:
        ok, err, rows = ld.fetch_new(session, access=access)
        if not ok and err:
            st.error(err)  # visible, never a silent fallback
        latest = next((r for r in reversed(rows) if r.get("kind") == "announcement"), None)
        if latest:
            st.markdown(f'<div class="lgd-announce"><strong>📣 Commissioner announcement</strong> · '
                        f'{html.escape(_ts(latest.get("created_at")))}<br>{html.escape(str(latest.get("body") or ""))}'
                        "</div>", unsafe_allow_html=True)
        st.markdown(transcript_html(access, rows), unsafe_allow_html=True)
        if access.is_commissioner and rows:
            with st.expander("Remove a message (commissioner)"):
                recent = list(reversed(rows[-15:]))
                pick = st.selectbox("Message", [r["message_id"] for r in recent], key="lgd_remove_pick",
                                    format_func=lambda mid: next(
                                        (f"{r.get('sender_name')}: {str(r.get('body'))[:60]}" for r in recent
                                         if r["message_id"] == mid), mid))
                st.button("Remove", key="lgd_remove_btn", on_click=_remove, args=(session, pick))

    _log()
    err = session.pop(ERROR_KEY, "")
    if err:
        st.error(err)
    if session.pop(ANNOUNCE_RESET_KEY, False):
        session[ANNOUNCE_KEY] = False
    announcing = False
    if access.is_commissioner:
        announcing = bool(st.toggle("📣 Post as announcement", key=ANNOUNCE_KEY,
                                    help="Pinned at the top of the room for every member. Commissioner only."))
    must_choose = False
    if not announcing:
        ids = [""] + [m["member_id"] for m in access.members if m["member_id"] not in access.viewer_ids]
        labels = {"": "Everyone"} | {mid: f"🔒 {_label(access, mid)} (private)" for mid in ids[1:]}
        must_choose = check_recipient(session, ids)
        if must_choose:
            st.warning("The manager you chose for a private message is no longer in this league's member list, so "
                       "the recipient was cleared. Nothing was sent. Choose who this message goes to.")
            st.button("Send it to everyone instead", key="lgd_to_everyone", on_click=_recipient_confirmed,
                      args=(session,))
        st.selectbox("Send to", ids, format_func=lambda v: labels.get(v, v), key=TO_KEY,
                     on_change=_recipient_confirmed, args=(session,),
                     help="Private messages are visible only to you and the member you choose.")
    st.text_area("Message", key=INPUT_KEY, max_chars=1000, height=80, label_visibility="collapsed",
                 placeholder="Message your league…")
    st.button(send_label(access, "" if announcing else str(session.get(TO_KEY) or ""), announcing), key="lgd_send",
              type="primary", on_click=_send, args=(session,), disabled=must_choose)


def roster_sections(access: ld.RoomAccess, online: set[str]) -> tuple[list[tuple[str, list[str]]], list[tuple[str, list[str]]]]:
    """(online managers' teams, other teams), each as (team, players). Reads the stored official rosters."""
    import league_trades as lt

    online_teams = {m["team"] for m in access.members if m["team"] and m["member_id"] in online}
    teams = lt.league_teams(access.document)
    first = [(t, lt.roster_names(access.document, t)) for t in teams if t in online_teams]
    rest = [(t, lt.roster_names(access.document, t)) for t in teams if t not in online_teams]
    return first, rest


def _render_rosters(st: Any, access: ld.RoomAccess, online: set[str] | None = None) -> None:
    first, rest = roster_sections(access, online or set())
    if not first and not rest:
        st.info("No official rosters stored for this league yet.")
        return
    if first:
        st.markdown("**Online now**")
        cols = st.columns(min(3, len(first)))
        for i, (team, players) in enumerate(first):
            with cols[i % len(cols)]:
                st.markdown(f"🟢 **{html.escape(team)}** ({len(players)})")
                st.markdown("\n".join(f"- {html.escape(n)}" for n in players) or "—")
    if rest:
        st.markdown("**Other teams**" if first else "**Teams**")
        for team, players in rest:
            with st.expander(f"{team} ({len(players)} players)"):
                st.write(", ".join(players) or "—")


def _stored_league_reader(session: dict[str, Any], access: ld.RoomAccess):
    """For a refreshing fragment: the room as drawn on its first call, then re-resolved against the STORED league on
    every refresh (membership is checked again each time; nothing comes from this session's copies)."""
    first = [access]

    def current() -> ld.RoomAccess:
        return first.pop() if first else ld.resolve_room(session, access.league_id)

    return current


def _render_rosters_live(st: Any, session: dict[str, Any], access: ld.RoomAccess, online: set[str] | None = None) -> None:
    current = _stored_league_reader(session, access)

    @st.fragment(run_every=LEAGUE_REFRESH_SEC)
    def _rosters() -> None:
        now = current()
        if not now.ok:
            st.info(now.reason)
            return
        _render_rosters(st, now, online)

    _rosters()


def _draw_completed_trades(st: Any, completed: list[dict[str, Any]]) -> None:
    st.markdown("**Completed trades**")
    if not completed:
        st.caption("No completed trades yet.")
    for r in completed:
        st.markdown(f"- {html.escape(_ts(r['when']))}: **{html.escape(r['a'])}** sent "
                    f"{html.escape(', '.join(r['a_gives']) or '—')} to **{html.escape(r['b'])}** for "
                    f"{html.escape(', '.join(r['b_gives']) or '—')}")


def _render_completed_trades(st: Any, session: dict[str, Any], access: ld.RoomAccess) -> None:
    """Completed trades are league news for every member (``ld.trade_summary``), refreshed from the stored league."""
    current = _stored_league_reader(session, access)

    @st.fragment(run_every=LEAGUE_REFRESH_SEC)
    def _completed() -> None:
        now = current()
        if not now.ok:
            st.info(now.reason)
            return
        _draw_completed_trades(st, ld.trade_summary(now)["completed"])

    _completed()


def standings_summary(document: dict | None):
    """(table, finalized weeks) — the league's official standings, the same numbers as League Standings."""
    try:
        from fantasy_season_results import official_standings

        doc = dict(document or {})
        workflow = dict(doc.get("workflow") or {})
        if isinstance(doc.get("season_ledger"), dict):  # the shared document keeps it at the top level
            workflow.setdefault("season_ledger", doc["season_ledger"])
        doc["workflow"] = workflow
        return official_standings(doc)
    except Exception:
        import pandas as pd

        return pd.DataFrame(), []


def _render_standings(st: Any, access: ld.RoomAccess) -> None:
    table, weeks = standings_summary(access.document)
    if table is None or getattr(table, "empty", True):
        st.info("No finalized weeks yet. Official standings appear here once the commissioner finalizes a week.")
        return
    st.caption(f"Official standings after {len(weeks)} finalized week{'s' if len(weeks) != 1 else ''} "
               "(same as League Standings).")
    st.dataframe(table, hide_index=True, use_container_width=True)



def _trade_action(session: dict[str, Any], action: str, proposal_id: str = "") -> None:
    import league_trades as lt

    access = ld.resolve_room(session, str(session.get(LEAGUE_ID_KEY) or ""))
    if action == "propose":
        ok, err, _ = lt.propose(session, access, partner=str(session.get("lgd_trade_partner") or ""),
                                give=list(session.get("lgd_trade_give") or []),
                                receive=list(session.get("lgd_trade_get") or []))
        if ok:
            session["lgd_trade_give"], session["lgd_trade_get"] = [], []
    elif action == "counter":
        ok, err, _ = lt.counter(session, access, proposal_id,
                                give=list(session.get(f"lgd_ctr_give_{proposal_id}") or []),
                                receive=list(session.get(f"lgd_ctr_get_{proposal_id}") or []))
    else:
        ok, err, _ = lt.respond(session, access, proposal_id, action)
    session[TRADE_ERROR_KEY if not ok else "_lgd_trade_ok"] = err if not ok else {
        "propose": "Offer sent.", "accept": "Trade accepted — official rosters updated.", "decline": "Offer declined.",
        "cancel": "Offer canceled.", "counter": "Counteroffer sent."}.get(action, "Done.")


def _trade_diag(session: Any, access: Any, me: str) -> None:
    """LGD_TRADE log line per render of the trade form (no secrets): what the form holds and the options it offers,
    to find why "You give" emptied before Send in cloud QA (2026-12-08)."""
    try:
        import json as _json
        import logging

        import league_trades as lt

        partner = str(session.get("lgd_trade_partner") or "")
        row = {"give": list(session.get("lgd_trade_give") or []), "get": list(session.get("lgd_trade_get") or []),
               "partner": partner, "me": me,
               "give_opts": lt.roster_names(access.document, me),
               "get_opts": lt.roster_names(access.document, partner) if partner else [],
               "revision": (access.document or {}).get("revision")}
        logging.getLogger("league_room_diag").warning("LGD_TRADE %s", _json.dumps(row, default=str))
    except Exception:
        pass


def _render_trades(st: Any, session: dict[str, Any], access: ld.RoomAccess) -> None:
    import league_trades as lt

    done = session.pop("_lgd_trade_ok", "")
    if done:
        st.success(done)
    err = session.pop(TRADE_ERROR_KEY, "")
    if err:
        st.error(err)
    summary = ld.trade_summary(access)
    gate = lt._gate(session, access)
    if gate:
        st.info(gate)
    else:
        me = access.team
        partners = [t for t in lt.league_teams(access.document) if t != me]
        _trade_diag(session, access, me)
        with st.expander("Propose a trade", expanded=not summary["pending"]):
            partner = st.selectbox("Trade with", partners, key="lgd_trade_partner")
            st.multiselect(f"You give ({me})", lt.roster_names(access.document, me), key="lgd_trade_give")
            st.multiselect(f"You get ({partner})", lt.roster_names(access.document, partner), key="lgd_trade_get")
            st.button("Send offer", key="lgd_trade_send", type="primary", on_click=_trade_action,
                      args=(session, "propose"))
        for r in summary["pending"]:
            with st.container(border=True):
                if r["direction"] == "received":
                    st.markdown(f"**{html.escape(r['a'])}** offers {html.escape(', '.join(r['a_gives']) or '—')} "
                                f"for your {html.escape(', '.join(r['b_gives']) or '—')}")
                    c1, c2 = st.columns(2)
                    c1.button("Accept", key=f"lgd_acc_{r['proposal_id']}", type="primary", on_click=_trade_action,
                              args=(session, "accept", r["proposal_id"]))
                    c2.button("Decline", key=f"lgd_dec_{r['proposal_id']}", on_click=_trade_action,
                              args=(session, "decline", r["proposal_id"]))
                    with st.expander("Counteroffer"):
                        st.multiselect(f"You give ({me})", lt.roster_names(access.document, me),
                                       default=[n for n in r["b_gives"] if n in lt.roster_names(access.document, me)],
                                       key=f"lgd_ctr_give_{r['proposal_id']}")
                        st.multiselect(f"You get ({r['a']})", lt.roster_names(access.document, r["a"]),
                                       default=[n for n in r["a_gives"] if n in lt.roster_names(access.document, r["a"])],
                                       key=f"lgd_ctr_get_{r['proposal_id']}")
                        st.button("Send counteroffer", key=f"lgd_ctr_{r['proposal_id']}", on_click=_trade_action,
                                  args=(session, "counter", r["proposal_id"]))
                else:
                    st.markdown(f"You offered {html.escape(', '.join(r['a_gives']) or '—')} to **{html.escape(r['b'])}** "
                                f"for {html.escape(', '.join(r['b_gives']) or '—')} · waiting for them")
                    st.button("Cancel offer", key=f"lgd_can_{r['proposal_id']}", on_click=_trade_action,
                              args=(session, "cancel", r["proposal_id"]))
    _render_completed_trades(st, session, access)
    st.button("Open the full Trade Center", key="lgd_trades", on_click=_open_trade_center, args=(session,),
              help="Trade analysis, history and commissioner tools.")


def _rule_action(session: dict[str, Any], status: str, rule_id: str = "") -> None:
    import league_rules as lr

    kind = str(session.get("lgd_rule_kind") or lr.HOUSE) if not rule_id else lr.HOUSE
    title = str(session.get("lgd_rule_title") or "") if not rule_id else ""
    text = str(session.get("lgd_rule_text") or "") if not rule_id else ""
    config = None
    if not rule_id and kind == lr.LINEUP_SLOTS:
        slots = [x for x in str(session.get("lgd_rule_slots") or "").replace(" ", "").split(",") if x]
        config = {"lineup_slots": slots, "roster_capacity": int(session.get("lgd_rule_roster") or 0)}
    ok, err, _ = lr.record(session, status=status, rule_id=rule_id, title=title, text=text, kind=kind, config=config)
    if ok and not rule_id:
        session["lgd_rule_title"] = ""
        session["lgd_rule_text"] = ""
    if not ok:
        session[RULE_ERROR_KEY] = err


def _render_rules(st: Any, session: dict[str, Any], access: ld.RoomAccess) -> None:
    import league_rules as lr

    rule_err = session.pop(RULE_ERROR_KEY, "")
    if rule_err:
        st.error(rule_err)

    # Refreshes on its own (QA 2026-12-01: another manager's confirmed rule didn't appear until a reload).
    @st.fragment(run_every=RULES_REFRESH_SEC)
    def _rules_list() -> None:
        _draw_rules(st, session, access)

    _rules_list()
    import league_rules as lr

    if access.is_commissioner:
        with st.expander("New rule (commissioner)"):
            kind = st.radio("Type", list(lr.KINDS), format_func=lambda k: lr.KINDS[k], key="lgd_rule_kind",
                            horizontal=True)
            if kind == lr.LINEUP_SLOTS:
                cur = lr.stored_lineup(access.league_id)
                if "lgd_rule_slots" not in session:
                    session["lgd_rule_slots"] = ", ".join(cur.get("lineup_slots") or [])
                if "lgd_rule_roster" not in session:
                    session["lgd_rule_roster"] = int(cur.get("roster_capacity") or 23)
                st.caption(f"Current: {', '.join(cur.get('lineup_slots') or []) or 'not set'}"
                           f"{'; roster size ' + str(cur['roster_capacity']) if cur.get('roster_capacity') else ''}")
                st.text_input("Starting slots (comma separated: C, 1B, 2B, 3B, SS, OF, UTIL)", key="lgd_rule_slots")
                st.number_input("Roster size (players per team)", min_value=1, max_value=60, key="lgd_rule_roster")
            else:
                st.text_input("Title", key="lgd_rule_title", max_chars=lr.TITLE_MAX)
                st.text_area("Rule", key="lgd_rule_text", max_chars=lr.TEXT_MAX, height=80)
            c1, c2 = st.columns(2)
            c1.button("Propose", key="lgd_rule_propose", on_click=_rule_action, args=(session, lr.PROPOSED))
            c2.button("Announce", key="lgd_rule_announce", on_click=_rule_action, args=(session, lr.ANNOUNCED))
            st.caption("A lineup-slots rule changes the league's settings when you confirm it (checked against "
                       "the stored league). A house rule records the league's agreement and history.")
    else:
        st.caption("Rules are set by the commissioner. Discuss any rule in the Discussion tab.")


def _draw_rules(st: Any, session: dict[str, Any], access: ld.RoomAccess) -> None:
    import league_rules as lr

    ok, err, rows = ld.fetch_new(session, access=access)
    if not ok and err:
        st.error(err)
    rules = lr.rule_states(rows)
    if not rules:
        st.caption("No league rules recorded yet.")
    for r in rules:
        with st.container(border=True):
            st.markdown(f"**{html.escape(r['title'])}** · {lr.LABELS[r['status']]} · {lr.KINDS.get(r['kind'], '')}")
            st.write(r["text"])
            st.caption(" → ".join(f"{lr.LABELS[h['status']]} ({_ts(h['at'])})" for h in r["history"]))
            if r["status"] == lr.CONFIRMED and r["kind"] == lr.LINEUP_SLOTS:
                st.caption("Applied to the league's lineup format and verified in the stored league.")
            if access.is_commissioner:
                nxt = [s for s in lr.ALLOWED.get(r["status"], set()) if s != r["status"]]
                cols = st.columns(max(1, len(nxt)))
                for i, status in enumerate(sorted(nxt)):
                    cols[i].button(f"Mark {lr.LABELS[status].lower()}", key=f"lgd_rule_{r['rule_id']}_{status}",
                                   on_click=_rule_action, args=(session, status, r["rule_id"]))

def completed_draft_room_league(session: dict[str, Any], room: dict[str, Any] | None) -> str:
    """The Shared League made from this completed Shared draft, if it exists and this account may read it."""
    try:
        from fantasy_shared_league_store import load_shared_league
        from shared_draft_identity import league_for_room, shared_room_code
    except ImportError:
        return ""
    code = shared_room_code(session, room)
    if not code:
        return ""
    league_id = league_for_room(session, code)
    return league_id if league_id and isinstance(load_shared_league(league_id), dict) else ""


ROOM_LEAGUE_WATCH_KEY = "_lgd_room_league_watch"
ROOM_LEAGUE_WATCH_SEC = 5.0
ROOM_LEAGUE_WATCH_LIMIT_SEC = 30 * 60


def _room_league_id(session: dict[str, Any], room: dict[str, Any] | None) -> str:
    try:
        from shared_draft_identity import league_for_room, shared_room_code
    except ImportError:
        return ""
    code = shared_room_code(session, room)
    return league_for_room(session, code) if code else ""


def room_league_stored(session: dict[str, Any], room: dict[str, Any] | None) -> bool:
    """Whether this Shared draft's league exists in the shared store: reads only its id, not the league."""
    league_id = _room_league_id(session, room)
    if not league_id:
        return False
    try:
        from fantasy_shared_league_store import get_shared_league_store

        store = get_shared_league_store()
        try:
            return bool(store.exists(league_id, fresh=True))
        except TypeError:  # a store without the fresh option
            return bool(store.exists(league_id))
    except Exception:
        return False


def _restart_room_league_watch(session: dict[str, Any], league_id: str) -> None:
    session[ROOM_LEAGUE_WATCH_KEY] = {"league_id": league_id, "since": time.time(), "manual": True}


def render_room_league_watch(st: Any, session: dict[str, Any], room: dict[str, Any] | None, *, key_prefix: str) -> None:
    """On a completed Shared draft whose league does not exist yet: every 5 s check only whether it exists, and redraw
    the page once when it does (the button "Enter League Discussion Room" then appears). The check runs alone, never the
    page, so nothing else on the screen is interrupted. After 30 minutes it stops and a button checks on demand."""
    league_id = _room_league_id(session, room)
    if not league_id:
        return
    watch = session.get(ROOM_LEAGUE_WATCH_KEY)
    if not isinstance(watch, dict) or watch.get("league_id") != league_id:
        watch = {"league_id": league_id, "since": time.time()}
        session[ROOM_LEAGUE_WATCH_KEY] = watch
    since = float(watch.get("since") or 0)
    if time.time() - since >= ROOM_LEAGUE_WATCH_LIMIT_SEC:
        st.caption("When the commissioner creates this draft's Shared League, you become a member automatically.")
        st.button("Check for the league", key=f"{key_prefix}_check_league_btn", use_container_width=True,
                  on_click=_restart_room_league_watch, args=(session, league_id),
                  help="Looks for this draft's Shared League now, then keeps checking for another 30 minutes.")
        return
    if watch.get("manual"):
        st.caption("This draft's Shared League has not been created yet. Checking again automatically.")
    fragment = getattr(st, "fragment", None)
    if not callable(fragment):
        return

    @fragment(run_every=ROOM_LEAGUE_WATCH_SEC)
    def _watch() -> None:
        if time.time() - since >= ROOM_LEAGUE_WATCH_LIMIT_SEC or room_league_stored(session, room):
            st.rerun()  # once: the page now shows the room button (or, after 30 minutes, the manual check)

    _watch()


def league_choices(session: dict[str, Any]) -> list[tuple[str, str, str]]:
    """(canonical league id, label, league context id) for the Shared Leagues in this account's library.
    The room still checks membership on the server for whichever league is chosen."""
    try:
        from fantasy_league_context import CONTEXT_TYPE_REAL_LEAGUE, list_league_contexts
        from fantasy_league_identity import resolve_canonical_league_id
    except ImportError:
        return []
    out, seen = [], set()
    for ctx in list_league_contexts(session):
        if str(ctx.get("context_type") or "") != CONTEXT_TYPE_REAL_LEAGUE:
            continue
        lid = str(resolve_canonical_league_id(ctx) or "").strip()
        if not lid or lid in seen:
            continue
        seen.add(lid)
        meta = ctx.get("metadata") if isinstance(ctx.get("metadata"), dict) else {}
        label = str(meta.get("league_name") or ctx.get("name") or ctx.get("display_name") or lid)
        out.append((lid, label, str(ctx.get("league_context_id") or "")))
    return out


def _switch_league(session: dict[str, Any], context_id: str = "") -> None:
    ctx_id = context_id or str(session.get("lgd_league_pick") or "")
    if not ctx_id:
        return
    ok, name = ld.switch_active_league(session, ctx_id)
    if ok:
        # Save now (QA 2026-12-01: a reload right after switching lost the choice before routine autosave).
        try:
            import streamlit as _st
            from baseball_persistent_state import force_save_baseball_state

            force_save_baseball_state(_st, reason="league_room_set_active")
        except Exception:
            pass
    session["_lgd_switch_flash" if ok else ERROR_KEY] = (
        f"Active league is now {name} (same as Saved Draft Library → Set active). Your drafts are unchanged."
        if ok else name)


def _league_picker(st: Any, session: dict[str, Any]) -> None:
    """Shows the active league; choosing another one makes IT the active league, explicitly."""
    choices = league_choices(session)
    if len(choices) < 2:
        return
    ctx_ids = [c[2] for c in choices]
    labels = {c[2]: c[1] for c in choices}
    try:
        from fantasy_league_context import get_active_league_context

        active = str((get_active_league_context(session, respect_source_priority=False) or {}).get("league_context_id") or "")
    except ImportError:
        active = ""
    if not session.get(LEAGUE_ID_KEY):  # following the active league: keep the picker on it
        session["lgd_league_pick"] = active if active in ctx_ids else ""
    labels[""] = "Choose a league…"
    st.selectbox("Active league", [""] + ctx_ids, format_func=lambda v: labels.get(v, v), key="lgd_league_pick",
                 on_change=_switch_league, args=(session,),
                 help="Switching here changes your active league, the same as Saved Draft Library → Set active. "
                      "Draft progress is not affected.")


def _active_league_note(st: Any, session: dict[str, Any], access: ld.RoomAccess) -> None:
    """Trades and lineup-rule confirmations act on the active league; offer to switch when this isn't it."""
    try:
        from fantasy_league_context import get_active_league_context
        from fantasy_league_identity import resolve_canonical_league_id
    except ImportError:
        return
    if str(resolve_canonical_league_id(get_active_league_context(session, respect_source_priority=False)) or "") == access.league_id:
        return
    ctx_id = next((c[2] for c in league_choices(session) if c[0] == access.league_id), "")
    if ctx_id:
        st.button("Make this my active league (to trade and apply rules from here)", key="lgd_make_active",
                  on_click=_switch_league, args=(session, ctx_id))


def render_room_entry_compact(st: Any, session: dict[str, Any]) -> None:
    """A small way into the room from a draft screen (the setup screen has the full two-button choice)."""
    from league_discussion_store import league_discussion_enabled

    if not league_discussion_enabled():
        session.pop(MODE_KEY, None)
        return
    st.button("💬 League Discussion Room", key="lgd_entry_compact", on_click=_open, args=(session,),
              help="Your league's room. Your draft stays exactly where it is; come back with Back to Live Draft.")
